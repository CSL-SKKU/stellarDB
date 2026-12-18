#include <math.h>
#include <stdio.h>
#include <stdlib.h>

enum { KEYS = 100000000, E_OPS = 2000000 };
static const double theta = 0.99;
static double zeta, eta;

static FILE *open_trace(const char *name, unsigned count)
{
    char path[64];
    snprintf(path, sizeof(path), "my_ycsb_%s.lc", name);
    FILE *file = fopen(path, "w");
    if (!file || fprintf(file, "%u", count) < 0 || fclose(file))
        exit(1);
    snprintf(path, sizeof(path), "my_ycsb_%s", name);
    file = fopen(path, "w");
    if (!file)
        exit(1);
    return file;
}

static void finish(FILE *file)
{
    if (ferror(file) || fclose(file))
        exit(1);
}

static unsigned load(void)
{
    unsigned *keys = malloc(KEYS * sizeof(*keys));
    if (!keys)
        exit(1);
    FILE *file = open_trace("load", KEYS);
    for (unsigned i = 0; i < KEYS; i++)
        keys[i] = i;

    srand(1);
    for (unsigned i = 0; i < KEYS - 1; i++) {
        unsigned j = i + rand() / (RAND_MAX / (KEYS - i) + 1);
        fprintf(file, "i %08u\n", keys[j]);
        keys[j] = keys[i];
    }
    fprintf(file, "i %08u\n", keys[KEYS - 1]);
    finish(file);
    free(keys);
    return rand();
}

static unsigned next_key(unsigned *seed, int zipf)
{
    unsigned r = rand_r(seed);
    if (!zipf)
        return r % KEYS;
    double u = (double)(r % RAND_MAX) / RAND_MAX;
    if (u * zeta < 1)
        return 0;
    if (u * zeta < 1 + pow(0.5, theta))
        return 1;
    return KEYS * pow(eta * u - eta + 1, 1 / (1 - theta));
}

static void workload(unsigned start, int zipf)
{
    FILE *a = open_trace(zipf ? "zipf_a" : "unif_a", KEYS);
    FILE *b = open_trace(zipf ? "zipf_b" : "unif_b", KEYS);
    FILE *c = open_trace(zipf ? "zipf_c" : "unif_c", KEYS);
    unsigned seed = start;
    for (unsigned i = 0; i < KEYS; i++) {
        unsigned key = next_key(&seed, zipf);
        unsigned op = rand_r(&seed) % 100;
        fprintf(a, "%c %08u\n", op >= 50 ? 'u' : 'r', key);
        fprintf(b, "%c %08u\n", op >= 95 ? 'u' : 'r', key);
        fprintf(c, "r %08u\n", key);
    }
    finish(a);
    finish(b);
    finish(c);

    FILE *e = open_trace(zipf ? "zipf_e" : "unif_e", E_OPS);
    seed = start;
    for (unsigned i = 0; i < E_OPS; i++) {
        int update = rand_r(&seed) % 100 >= 95;
        unsigned key = next_key(&seed, zipf);
        int length = update ? 0 : (rand_r(&seed) % KEYS) % 99 + 1;
        fprintf(e, "%c %08u %d\n", update ? 'u' : 's', key, length);
    }
    finish(e);
}

int main(void)
{
    unsigned seed = load();
    workload(seed, 0);
    for (unsigned i = 1; i <= KEYS; i++)
        zeta += 1 / pow(i, theta);
    eta = (1 - pow(2.0 / KEYS, 1 - theta)) / (1 - (1 + 1 / pow(2, theta)) / zeta);
    workload(seed, 1);
    return 0;
}
