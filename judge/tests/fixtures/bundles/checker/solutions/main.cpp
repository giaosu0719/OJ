#include <bits/stdc++.h>
using namespace std;

// Prints the largest proper divisor (n / smallest prime factor), or -1 if n is prime.
int main() {
    long long n;
    cin >> n;
    for (long long d = 2; d * d <= n; d++) {
        if (n % d == 0) {
            cout << n / d << "\n";
            return 0;
        }
    }
    cout << -1 << "\n";
    return 0;
}
