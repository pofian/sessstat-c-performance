#define _GNU_SOURCE

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define MAX_LINE_LEN 512
#define IP_STR_LEN 24
#define MAX_PATH_LEN 192
#define TOP_N 10
#define MAX_CLIENT_KEYS 262144
#define HASH_SLOTS (1u << 19)
#define DEFAULT_THREADS 4
#define MAX_THREADS 8

struct client_entry {
	char ip[IP_STR_LEN];
	unsigned long reqs;
	unsigned long bytes;
};

struct http_entry {
	char ip[IP_STR_LEN];
	char path[MAX_PATH_LEN];
	unsigned long bytes;
};

struct worker {
	const char *data;
	size_t data_len;
	size_t start;
	size_t end;
	unsigned int index;
	struct client_entry *clients;
	size_t client_count;
	uint32_t *buckets;
	struct http_entry responses[TOP_N];
	size_t response_count;
	int error;
};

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

static int parse_log_line(const char *line, char *ip, char *path,
			  unsigned long *bytes)
{
	const char *cursor = line;
	char method[16];
	unsigned long status;

	return parse_word(&cursor, ip, IP_STR_LEN - 1) &&
	       parse_word(&cursor, method, sizeof method - 1) &&
	       parse_word(&cursor, path, MAX_PATH_LEN - 1) &&
	       parse_ulong(&cursor, &status) &&
	       parse_ulong(&cursor, bytes);
}

static unsigned hash_ip(const char *ip)
{
	unsigned h = 2166136261u;

	while (*ip) {
		h ^= (unsigned char)*ip++;
		h *= 16777619u;
	}
	return h;
}

static struct client_entry *find_add_client(struct worker *worker,
					     const char *ip)
{
	unsigned h = hash_ip(ip) & (HASH_SLOTS - 1);

	for (;;) {
		uint32_t bucket = worker->buckets[h];
		if (!bucket)
			break;
		if (strcmp(worker->clients[bucket - 1].ip, ip) == 0)
			return &worker->clients[bucket - 1];
		h = (h + 1) & (HASH_SLOTS - 1);
	}

	if (worker->client_count == MAX_CLIENT_KEYS) {
		worker->error = EOVERFLOW;
		return NULL;
	}
	struct client_entry *entry = &worker->clients[worker->client_count];
	snprintf(entry->ip, sizeof entry->ip, "%s", ip);
	entry->reqs = 0;
	entry->bytes = 0;
	worker->buckets[h] = (uint32_t)(++worker->client_count);
	return entry;
}

static int cmp_resp(const struct http_entry *x, const struct http_entry *y)
{
	if (x->bytes != y->bytes)
		return x->bytes < y->bytes ? 1 : -1;
	int c = strcmp(x->ip, y->ip);
	if (c)
		return c;
	return strcmp(x->path, y->path);
}

static void store_response(struct worker *worker, const char *ip,
			   const char *path, unsigned long bytes)
{
	struct http_entry entry;
	size_t pos = 0;

	snprintf(entry.ip, sizeof entry.ip, "%s", ip);
	snprintf(entry.path, sizeof entry.path, "%s", path);
	entry.bytes = bytes;

	while (pos < worker->response_count &&
	       cmp_resp(&worker->responses[pos], &entry) <= 0)
		pos++;
	if (pos == TOP_N)
		return;

	if (worker->response_count < TOP_N)
		worker->response_count++;
	for (size_t i = worker->response_count - 1; i > pos; i--)
		worker->responses[i] = worker->responses[i - 1];
	worker->responses[pos] = entry;
}

static long read_line(const struct worker *worker, size_t *position,
		      char *line, size_t capacity)
{
	size_t n = 0;

	while (*position < worker->data_len) {
		char c = worker->data[(*position)++];
		if (c == '\n')
			break;
		if (n + 1 < capacity)
			line[n++] = c;
	}
	line[n] = '\0';
	return (long)n;
}

static int pin_worker_to_available_cpu(unsigned int worker_index)
{
	cpu_set_t allowed, selected;
	if (sched_getaffinity(0, sizeof allowed, &allowed) < 0)
		return errno;

	int cpu = -1;
	unsigned int available_index = 0;
	for (int candidate = 0; candidate < CPU_SETSIZE; candidate++) {
		if (!CPU_ISSET(candidate, &allowed))
			continue;
		if (available_index++ == worker_index) {
			cpu = candidate;
			break;
		}
	}
	if (cpu < 0)
		return EINVAL;

	CPU_ZERO(&selected);
	CPU_SET(cpu, &selected);
	return pthread_setaffinity_np(pthread_self(), sizeof selected, &selected);
}

static void *process_range(void *arg)
{
	struct worker *worker = arg;
	int affinity_error = pin_worker_to_available_cpu(worker->index);
	if (affinity_error) {
		worker->error = affinity_error;
		return NULL;
	}

	size_t position = worker->start;
	if (position > 0 && worker->data[position - 1] != '\n') {
		while (position < worker->data_len &&
		       worker->data[position] != '\n')
			position++;
		if (position < worker->data_len)
			position++;
	}

	char line[MAX_LINE_LEN];
	while (position < worker->end && position < worker->data_len) {
		long length = read_line(worker, &position, line, sizeof line);
		if (length <= 0)
			break;

		char ip[IP_STR_LEN], path[MAX_PATH_LEN];
		unsigned long bytes;
		if (!parse_log_line(line, ip, path, &bytes))
			continue;

		struct client_entry *client = find_add_client(worker, ip);
		if (!client)
			return NULL;
		client->reqs++;
		client->bytes += bytes;
		store_response(worker, ip, path, bytes);
	}
	return NULL;
}

static int cmp_bytes(const void *a, const void *b)
{
	const struct client_entry *x = a, *y = b;

	if (x->bytes != y->bytes)
		return x->bytes < y->bytes ? 1 : -1;
	return strcmp(x->ip, y->ip);
}

static int cmp_reqs(const void *a, const void *b)
{
	const struct client_entry *x = a, *y = b;

	if (x->reqs != y->reqs)
		return x->reqs < y->reqs ? 1 : -1;
	return strcmp(x->ip, y->ip);
}

static int parse_thread_count(unsigned int *thread_count)
{
	const char *setting = getenv("SESSSTAT_THREADS");
	if (!setting || !*setting) {
		*thread_count = DEFAULT_THREADS;
		return 1;
	}

	char *end;
	errno = 0;
	unsigned long value = strtoul(setting, &end, 10);
	if (errno || *end || value == 0 || value > MAX_THREADS)
		return 0;
	*thread_count = (unsigned int)value;
	return 1;
}

static int merge_clients(struct worker *workers, unsigned int thread_count,
			 struct worker *merged)
{
	for (unsigned int t = 0; t < thread_count; t++) {
		for (size_t i = 0; i < workers[t].client_count; i++) {
			struct client_entry *source = &workers[t].clients[i];
			struct client_entry *dest = find_add_client(merged, source->ip);
			if (!dest)
				return 0;
			dest->reqs += source->reqs;
			dest->bytes += source->bytes;
		}

		for (size_t i = 0; i < workers[t].response_count; i++) {
			struct http_entry *response = &workers[t].responses[i];
			size_t pos = 0;
			while (pos < merged->response_count &&
			       cmp_resp(&merged->responses[pos], response) <= 0)
				pos++;
			if (pos == TOP_N)
				continue;
			if (merged->response_count < TOP_N)
				merged->response_count++;
			for (size_t j = merged->response_count - 1; j > pos; j--)
				merged->responses[j] = merged->responses[j - 1];
			merged->responses[pos] = *response;
		}
	}
	return 1;
}

static void report_results(struct worker *merged)
{
	qsort(merged->clients, merged->client_count, sizeof *merged->clients,
	      cmp_bytes);
	printf("== top %d clients by bytes\n", TOP_N);
	for (size_t i = 0; i < merged->client_count && i < TOP_N; i++)
		printf("%-15s %12lu %10lu\n", merged->clients[i].ip,
		       merged->clients[i].bytes, merged->clients[i].reqs);

	qsort(merged->clients, merged->client_count, sizeof *merged->clients,
	      cmp_reqs);
	printf("== top %d clients by requests\n", TOP_N);
	for (size_t i = 0; i < merged->client_count && i < TOP_N; i++)
		printf("%-15s %12lu %10lu\n", merged->clients[i].ip,
		       merged->clients[i].reqs, merged->clients[i].bytes);

	printf("== top %d responses\n", TOP_N);
	for (size_t i = 0; i < merged->response_count; i++)
		printf("%-15s %8lu %s\n", merged->responses[i].ip,
		       merged->responses[i].bytes, merged->responses[i].path);
}

static void free_workers(struct worker *workers, unsigned int thread_count)
{
	if (!workers)
		return;
	for (unsigned int i = 0; i < thread_count; i++) {
		free(workers[i].clients);
		free(workers[i].buckets);
	}
	free(workers);
}

int main(int argc, char **argv)
{
	if (argc != 2) {
		fprintf(stderr, "usage: %s <access.log>\n", argv[0]);
		return 1;
	}

	unsigned int thread_count;
	if (!parse_thread_count(&thread_count)) {
		fprintf(stderr, "sessstat-t6: SESSSTAT_THREADS must be between 1 and %d\n",
			MAX_THREADS);
		return 1;
	}

	int fd = open(argv[1], O_RDONLY);
	if (fd < 0) {
		perror("open");
		return 1;
	}
	struct stat st;
	if (fstat(fd, &st) < 0) {
		perror("fstat");
		close(fd);
		return 1;
	}
	if ((uintmax_t)st.st_size > SIZE_MAX) {
		fprintf(stderr, "sessstat-t6: input file is too large\n");
		close(fd);
		return 1;
	}

	size_t data_len = (size_t)st.st_size;
	const char *data = NULL;
	if (data_len > 0) {
		void *mapping = mmap(NULL, data_len, PROT_READ, MAP_PRIVATE, fd, 0);
		if (mapping == MAP_FAILED) {
			perror("mmap");
			close(fd);
			return 1;
		}
		data = mapping;
		if (madvise(mapping, data_len, MADV_SEQUENTIAL) < 0) {
			perror("madvise");
			munmap(mapping, data_len);
			close(fd);
			return 1;
		}
	}
	close(fd);

	struct worker *workers = calloc(thread_count, sizeof *workers);
	pthread_t *threads = calloc(thread_count, sizeof *threads);
	if (!workers || !threads) {
		perror("calloc");
		free(workers);
		free(threads);
		if (data)
			munmap((void *)data, data_len);
		return 1;
	}

	struct worker merged = {0};
	merged.clients = calloc(MAX_CLIENT_KEYS, sizeof *merged.clients);
	merged.buckets = calloc(HASH_SLOTS, sizeof *merged.buckets);
	if (!merged.clients || !merged.buckets) {
		perror("calloc");
		free(merged.clients);
		free(merged.buckets);
		free(threads);
		free_workers(workers, thread_count);
		if (data)
			munmap((void *)data, data_len);
		return 1;
	}

	int failed = 0;
	unsigned int started = 0;
	size_t base_size = data_len / thread_count;
	size_t extra_bytes = data_len % thread_count;
	for (unsigned int i = 0; i < thread_count; i++) {
		struct worker *worker = &workers[i];
		worker->data = data;
		worker->data_len = data_len;
		worker->index = i;
		worker->start = i * base_size +
				(i < extra_bytes ? i : extra_bytes);
		worker->end = worker->start + base_size + (i < extra_bytes);
		worker->clients = calloc(MAX_CLIENT_KEYS, sizeof *worker->clients);
		worker->buckets = calloc(HASH_SLOTS, sizeof *worker->buckets);
		if (!worker->clients || !worker->buckets) {
			perror("calloc");
			failed = 1;
			break;
		}
		int rc = pthread_create(&threads[i], NULL, process_range, worker);
		if (rc) {
			fprintf(stderr, "pthread_create: %s\n", strerror(rc));
			failed = 1;
			break;
		}
		started++;
	}

	for (unsigned int i = 0; i < started; i++) {
		int rc = pthread_join(threads[i], NULL);
		if (rc) {
			fprintf(stderr, "pthread_join: %s\n", strerror(rc));
			failed = 1;
		}
		if (workers[i].error) {
			fprintf(stderr, "sessstat-t6: worker %u: %s\n", i,
				strerror(workers[i].error));
			failed = 1;
		}
	}

	if (!failed && started == thread_count &&
	    merge_clients(workers, thread_count, &merged)) {
		report_results(&merged);
	} else if (!failed) {
		fprintf(stderr, "sessstat-t6: failed to merge client tables\n");
		failed = 1;
	}

	free(merged.clients);
	free(merged.buckets);
	free(threads);
	free_workers(workers, thread_count);
	if (data)
		munmap((void *)data, data_len);
	return failed ? 1 : 0;
}
