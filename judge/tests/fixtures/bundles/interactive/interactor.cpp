#include "testlib.h"

using namespace std;

// Sends n, answers "? y" queries with "<", ">" or "=", and enforces the query limit.
// Answer semantics: "<" means x < y, ">" means x > y, "=" means x == y (ends the interaction).
int main(int argc, char *argv[]) {
    registerInteraction(argc, argv);

    const int LIMIT = 25;
    int n = inf.readInt(2, 1000000, "n");
    int x = inf.readInt(1, n, "x");
    int refx = ans.readInt(1, n, "answer");
    if (refx != x)
        quitf(_fail, "answer file says %d but input says %d", refx, x);

    cout << n << endl;

    int queries = 0;
    while (true) {
        if (ouf.seekEof())
            quitf(_wa, "contestant stopped after %d queries without guessing %d", queries, x);
        std::string tok = ouf.readToken();
        if (tok != "?")
            quitf(_wa, "expected '?' but got '%s'", tok.c_str());
        int y = ouf.readInt(1, n, "query");
        queries++;
        if (queries > LIMIT)
            quitf(_wa, "more than %d queries", LIMIT);
        if (y == x) {
            cout << "=" << endl;
            quitf(_ok, "guessed %d in %d queries", x, queries);
        }
        cout << (x < y ? "<" : ">") << endl;
    }
}
