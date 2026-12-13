This is an interactive problem. The judge has a hidden integer ~x~ with ~1 \le x \le n~.

The first line of input contains ~n~ (~2 \le n \le 10^6~). Your program reads it from standard input. Then you may ask at most ~25~ questions of the form ~? y~ (with ~1 \le y \le n~), printing them to standard output and flushing after each one. The judge answers on standard input:

- ~<~ if ~x < y~,
- ~>~ if ~x > y~,
- ~=~ if ~x = y~. The interaction ends at this point.

Asking more than ~25~ questions, or stopping before the judge answers ~=~, is a wrong answer.

$$
2 \le n \le 10^6, \quad 1 \le x \le n
$$
