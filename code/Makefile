CC      ?= gcc
CFLAGS  ?= -O2 -g -Wall -Wextra
SRC      = sessstat_opt.c
DATA     = access.log
GENARGS  = --lines 400000 --keys 20000 --paths 4000

all: gen sessstat sessstat-opt

gen: gen.c
	$(CC) $(CFLAGS) -o $@ $< -lm

# the untouched program you were given
sessstat: sessstat.c
	$(CC) $(CFLAGS) -o $@ $<

# your version
sessstat-opt: $(SRC)
	$(CC) $(CFLAGS) -o $@ $<

data: $(DATA)

$(DATA): gen
	./gen $(GENARGS) > $@

# both versions must print exactly the same thing
check: sessstat sessstat-opt data
	@./sessstat     $(DATA) | sha256sum | sed 's/^/baseline /'
	@./sessstat-opt $(DATA) | sha256sum | sed 's/^/yours    /'

clean:
	rm -f gen sessstat sessstat-opt

.PHONY: all data check clean
