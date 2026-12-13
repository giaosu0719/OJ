#include <bits/stdc++.h>
using namespace std;

// Binary search: at most ceil(log2(10^6)) = 20 queries.
int main() {
    int n;
    cin >> n;
    int lo = 1, hi = n;
    while (lo <= hi) {
        int mid = lo + (hi - lo) / 2;
        cout << "? " << mid << endl;
        string s;
        cin >> s;
        if (s == "=") return 0;
        if (s == "<") hi = mid - 1;
        else lo = mid + 1;
    }
    return 0;
}
