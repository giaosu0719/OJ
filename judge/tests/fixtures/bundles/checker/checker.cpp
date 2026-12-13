#include "testlib.h"

// Accepts any proper divisor of n when the reference found one, and -1 only when n is prime.
int main(int argc, char *argv[]) {
    registerTestlibCmd(argc, argv);

    long long n = inf.readLong(2, 1000000000LL, "n");
    long long ref = ans.readLong(-1, 1000000000LL, "reference");

    if (ref != -1 && (ref <= 1 || ref >= n || n % ref != 0))
        quitf(_fail, "reference answer %lld is not a proper divisor of %lld", ref, n);

    long long got = ouf.readLong(-1000000000LL, 1000000000LL, "contestant answer");
    if (!ouf.seekEof())
        quitf(_pe, "extra output after the answer");

    if (ref == -1) {
        if (got != -1)
            quitf(_wa, "%lld is prime, expected -1 but got %lld", n, got);
        quitf(_ok, "prime");
    }

    if (got == -1)
        quitf(_wa, "%lld has a proper divisor, but -1 was printed", n);
    if (got <= 1 || got >= n)
        quitf(_wa, "%lld is not in (1, %lld)", got, n);
    if (n % got != 0)
        quitf(_wa, "%lld does not divide %lld", got, n);

    quitf(_ok, "divisor %lld of %lld", got, n);
}
