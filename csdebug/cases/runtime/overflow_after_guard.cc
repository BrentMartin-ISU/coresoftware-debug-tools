// Runs the case with 11 values for 10 slots: the write one past the array is silent (a blind spot of UBSan's bounds).
#include "../overflow_after_guard.cc"

int main()
{
  static Hits hits;  // static: the stray write must not land in a stack frame
  fillHits(hits, std::vector<float>(11, 1.F));
  return 0;
}
