#include <bits/stdc++.h>
using namespace std;

// Wrong: linear search from 1, exceeds 25 queries when x > 25.
int main() {
    int n;
    cin >> n;
    for (int y = 1; y <= n; y++) {
        cout << "? " << y << endl;
        string s;
        cin >> s;
        if (s == "=") return 0;
    }
    return 0;
}
