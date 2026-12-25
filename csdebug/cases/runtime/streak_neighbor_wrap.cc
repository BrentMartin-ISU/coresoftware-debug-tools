// Runs the case: the read one past the row is reported by the assertion, and the program goes on.
#include "../streak_neighbor_wrap.cc"

int main() { return streakAtPhiZero() > 0.F; }
