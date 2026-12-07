/*
 * sessstat_t4_parse.c - buffered input with a manual HTTP log parser.
 *
 * Usage: `./sessstat access.log`
 *
 * The log format is one request per line:
 *
 *     10.0.12.7 GET /api/v1/items/4242?fields=name,price&page=3 200 5321
 *
 * The program prints three tables:
 *   1. the 10 clients that transferred the most bytes
 *   2. the 10 clients that made the most requests
 *   3. the 10 largest responses
 */
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* Max line length (used by log parser). */
#define MAX_LINE_LEN  512
/* Max. length of a dot-decimal IP string */
#define IP_STR_LEN   24
/* Max. length of a path item */
#define MAX_PATH_LEN   192
/* How many clients/reponses to report */
#define TOP_N    10
/* Max. client keys (i.e., unique IP addresses) */
#define MAX_CLIENT_KEYS 262144
/* Number of hash buckets; must stay strictly larger than MAX_CLIENT_KEYS:
 * with every slot taken, a probe for a key that is not present would never
 * find an empty slot! */
#define HASH_SLOTS (1u << 19)
#define READ_BUFFER_SIZE (64u * 1024u)

/** The entry stored for each client (including the key: its unique IP addr.) */
struct client_entry {
	char ip[IP_STR_LEN];
	unsigned long reqs;
	unsigned long bytes;
};

/* The client table: one entry per distinct client, in arrival order */
static struct client_entry *client_tbl;
/* Current number of client keys stored. */
static size_t client_nkeys;
/* Maps hash number to client_tbl index: 0 = empty, otherwise entry index + 1 */
static uint32_t client_buckets[HASH_SLOTS];

/** The web request/response entry stored */
struct http_entry {
	char ip[IP_STR_LEN];
	char path[MAX_PATH_LEN];
	unsigned long bytes;
};

/* Linked list node used to store all responses */
struct resp_node {
	struct resp_node *next;
	struct http_entry data;
};
static struct resp_node *responses;

struct line_reader {
	int fd;
	char data[READ_BUFFER_SIZE];
	size_t pos;
	size_t len;
};

/* ---------- implementation ---------- */

/** Reads one line. Returns the length, or 0 at end of file. */
static long read_line(struct line_reader *reader, char *buf, size_t cap)
{
	size_t n = 0;

	for (;;) {
		char c;

		if (reader->pos == reader->len) {
			ssize_t r;

			do {
				r = read(reader->fd, reader->data, sizeof reader->data);
			} while (r < 0 && errno == EINTR);

			if (r == 0)
				break;
			if (r < 0) {
				perror("read");
				exit(1);
			}
			reader->pos = 0;
			reader->len = (size_t)r;
		}

		c = reader->data[reader->pos++];
		if (c == '\n')
			break;
		if (n + 1 < cap)
			buf[n++] = c;
	}
	buf[n] = '\0';
	return (long)n;
}

static int parse_word(const char **cursor, char *dest, size_t width)
{
	const char *p = *cursor;
	size_t n = 0;

	while (*p && isspace((unsigned char)*p))
		p++;
	while (*p && !isspace((unsigned char)*p) && n < width)
		dest[n++] = *p++;
	dest[n] = '\0';
	*cursor = p;
	return n != 0;
}

static int parse_ulong(const char **cursor, unsigned long *value)
{
	const char *p = *cursor;
	unsigned long n = 0;
	int negative = 0;
	int digits = 0;

	while (*p && isspace((unsigned char)*p))
		p++;
	if (*p == '+' || *p == '-') {
		negative = *p == '-';
		p++;
	}
	while (*p >= '0' && *p <= '9') {
		n = n * 10 + (unsigned long)(*p - '0');
		p++;
		digits = 1;
	}
	if (!digits)
		return 0;

	*value = negative ? 0ul - n : n;
	*cursor = p;
	return 1;
}

static int parse_log_line(const char *line, char *ip, char *method, char *path,
			  unsigned long *status, unsigned long *bytes)
{
	const char *cursor = line;

	return parse_word(&cursor, ip, IP_STR_LEN - 1) &&
	       parse_word(&cursor, method, 15) &&
	       parse_word(&cursor, path, MAX_PATH_LEN - 1) &&
	       parse_ulong(&cursor, status) &&
	       parse_ulong(&cursor, bytes);
}

/** Hash an IP address string */
static unsigned hash_ip(const char *ip)
{
	unsigned h = 2166136261u;  /* FNV-1a over the dotted-quad text */

	while (*ip) {
		h ^= (unsigned char)*ip++;
		h *= 16777619u;
	}
	return h;
}

/**
 * Find the row for this client, adding it on first sight.
 *
 * Open addressing with linear probing. The key is still the IP text; hashing
 * the packed 32-bit address (inet_aton) is a separate step, kept out of this
 * change on purpose so that each version can be measured on its own. */
static struct client_entry *find_add_client_entry(const char *ip)
{
	unsigned h = hash_ip(ip) & (HASH_SLOTS - 1);

	for (;;) {
		uint32_t b = client_buckets[h];
		if (!b)
			break; /* slot is free, will use it below to add the entry */
		if (strcmp(client_tbl[b - 1].ip, ip) == 0)
			/* already found, return it */
			return &client_tbl[b - 1];
		// current slot is occupied for a different client... try the next slot!
		h = (h + 1) & (HASH_SLOTS - 1);
	}

	if (client_nkeys == MAX_CLIENT_KEYS) {
		fprintf(stderr, "sessstat: too many distinct clients\n");
		exit(1);
	}
	snprintf(client_tbl[client_nkeys].ip, IP_STR_LEN, "%s", ip);
	client_tbl[client_nkeys].reqs = 0;
	client_tbl[client_nkeys].bytes = 0;
	client_buckets[h] = (uint32_t)(++client_nkeys);
	return &client_tbl[client_nkeys - 1];
}

static void store_resp_entry(const char *ip, const char *path, unsigned long bytes)
{
	struct resp_node *n = malloc(sizeof *n);
	if (!n) {
		perror("malloc");
		exit(1);
	}

	snprintf(n->data.ip, sizeof n->data.ip, "%s", ip);
	snprintf(n->data.path, sizeof n->data.path, "%s", path);
	n->data.bytes = bytes;
	n->next = responses;
	responses = n;
}

static int cmp_reqs(const void *a, const void *b)
{
	const struct client_entry *x = a, *y = b;

	if (x->reqs != y->reqs)
		return x->reqs < y->reqs ? 1 : -1;	/* descending */
	return strcmp(x->ip, y->ip);
}

static int cmp_bytes(const void *a, const void *b)
{
	const struct client_entry *x = a, *y = b;

	if (x->bytes != y->bytes)
		return x->bytes < y->bytes ? 1 : -1;
	return strcmp(x->ip, y->ip);
}

static int cmp_resp(const void *a, const void *b)
{
	const struct http_entry *x = a, *y = b;
	int c;

	if (x->bytes != y->bytes)
		return x->bytes < y->bytes ? 1 : -1;
	c = strcmp(x->ip, y->ip);
	if (c)
		return c;
	return strcmp(x->path, y->path);
}

static void report_top_clients(void)
{
	size_t i;

	qsort(client_tbl, client_nkeys, sizeof *client_tbl, cmp_bytes);
	printf("== top %d clients by bytes\n", TOP_N);
	for (i = 0; i < client_nkeys && i < TOP_N; i++)
		printf("%-15s %12lu %10lu\n", client_tbl[i].ip, client_tbl[i].bytes,
		       client_tbl[i].reqs);

	qsort(client_tbl, client_nkeys, sizeof *client_tbl, cmp_reqs);
	printf("== top %d clients by requests\n", TOP_N);
	for (i = 0; i < client_nkeys && i < TOP_N; i++)
		printf("%-15s %12lu %10lu\n", client_tbl[i].ip, client_tbl[i].reqs,
		       client_tbl[i].bytes);
}

static void report_top_responses(void)
{
	struct resp_node *n;
	struct http_entry *arr;
	size_t cnt = 0, i = 0;

	for (n = responses; n; n = n->next)
		cnt++;
	arr = malloc(cnt * sizeof *arr);
	if (!arr) {
		perror("malloc");
		exit(1);
	}
	/* Clone the linked into an array for sorting */
	for (n = responses; n; n = n->next) {
		snprintf(arr[i].ip, IP_STR_LEN, "%s", n->data.ip);
		snprintf(arr[i].path, MAX_PATH_LEN, "%s", n->data.path);
		arr[i].bytes = n->data.bytes;
		i++;
	}
	qsort(arr, cnt, sizeof *arr, cmp_resp);
	printf("== top %d responses\n", TOP_N);
	for (i = 0; i < cnt && i < TOP_N; i++)
		printf("%-15s %8lu %s\n", arr[i].ip, arr[i].bytes, arr[i].path);
	free(arr);

	while (responses) {
		n = responses->next;
		free(responses);
		responses = n;
	}
}

int main(int argc, char **argv)
{
	char line[MAX_LINE_LEN];
	struct line_reader reader;
	int fd;

	if (argc != 2) {
		fprintf(stderr, "usage: %s <access.log>\n", argv[0]);
		return 1;
	}
	fd = open(argv[1], O_RDONLY);
	if (fd < 0) {
		perror("open");
		return 1;
	}
	reader.fd = fd;
	reader.pos = 0;
	reader.len = 0;

	client_tbl = calloc(MAX_CLIENT_KEYS, sizeof *client_tbl);
	if (!client_tbl) {
		perror("calloc");
		return 1;
	}

	while (read_line(&reader, line, sizeof line) > 0) {
		char ip[IP_STR_LEN], method[16], path[MAX_PATH_LEN];
		unsigned long status, bytes;
		struct client_entry *e;

		if (!parse_log_line(line, ip, method, path, &status, &bytes))
			continue;

		e = find_add_client_entry(ip);
		e->reqs++;
		e->bytes += bytes;
		store_resp_entry(ip, path, bytes);
	}

	close(fd);
	report_top_clients();
	report_top_responses();
	free(client_tbl);

	return 0;
}
