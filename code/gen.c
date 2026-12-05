/**
 * gen.c - deterministic synthetic access-log generator.
 *
 * usage: ./gen --lines N --keys K --paths P [--seed S] [--skew X] > access.log
 *
 * Every run with the same arguments produces byte-identical output.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

static unsigned long long rng_state;

static void seed(unsigned long long s)
{
	/* yep, this is the 64-bit golden ratio ;) */
	rng_state = s ? s : 0x9e3779b97f4a7c15ULL;
}

/* XORShift64 deterministic RNG */
static unsigned long long rnd64(void)
{
	rng_state ^= rng_state << 13;
	rng_state ^= rng_state >> 7;
	rng_state ^= rng_state << 17;
	return rng_state;
}

static double rnd01(void)
{
	return (double)(rnd64() >> 11) * (1.0 / 9007199254740992.0);
}

static const char *resources[] = {
	"users", "items", "orders", "search", "images", "sessions", "cart"
};
#define NRES (sizeof(resources) / sizeof(resources[0]))

int main(int argc, char **argv)
{
	unsigned long lines = 400000, keys = 20000, paths = 4000;
	unsigned long long sd = 1234;
	double skew = 1.0;
	unsigned long i;

	for (i = 1; i + 1 < (unsigned long)argc; i += 2) {
		if (!strcmp(argv[i], "--lines"))
			lines = strtoul(argv[i + 1], NULL, 10);
		else if (!strcmp(argv[i], "--keys"))
			keys = strtoul(argv[i + 1], NULL, 10);
		else if (!strcmp(argv[i], "--paths"))
			paths = strtoul(argv[i + 1], NULL, 10);
		else if (!strcmp(argv[i], "--seed"))
			sd = strtoull(argv[i + 1], NULL, 10);
		else if (!strcmp(argv[i], "--skew"))
			skew = atof(argv[i + 1]);
		else {
			fprintf(stderr, "unknown option %s\n", argv[i]);
			return 1;
		}
	}

	if (!keys || keys > (1UL << 24) || !paths) {
		fprintf(stderr, "bad --keys/--paths\n");
		return 1;
	}

	seed(sd);

	for (i = 0; i < lines; i++) {
		/*
		 * Key index. skew == 1.0 is the common case: use integer arithmetic
		 * only, so the generated file does not depend on the libm version.
		 */
		unsigned long k;
		unsigned long p, a, b, c, id, bytes, status;

		if (skew == 1.0) {
			k = rnd64() % keys;
		} else {
			double u = rnd01();

			k = (unsigned long)(pow(u, skew) * (double)keys);
			if (k >= keys)
				k = keys - 1;
		}

		a = (k >> 16) & 0xff;
		b = (k >> 8) & 0xff;
		c = k & 0xff;

		p = rnd64() % paths;
		id = rnd64() % 100000;
		bytes = 200 + rnd64() % 100000;
		status = (rnd64() % 100) < 92 ? 200 : ((rnd64() % 2) ? 404 : 500);

		printf("10.%lu.%lu.%lu GET /api/v1/%s/%lu?fields=name,price&page=%lu %lu %lu\n",
		       a, b, c, resources[p % NRES], id, p % 17, status, bytes);
	}

	return 0;
}
