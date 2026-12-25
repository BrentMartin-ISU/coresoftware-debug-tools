// Runs the case with a null track: the report comes first, then the real null read ends the program.
#include "../null_after_check_logged.cc"

void logMissing(const char *) {}

int main() { return crossingOf(nullptr); }
