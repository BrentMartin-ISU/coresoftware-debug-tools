// Runs the case with a key that is not in the map: find returns nullptr, and the read of it ends the program.
#include "../null_return_unchecked.cc"

int main()
{
  std::map<int, Track *> tracks;
  return crossingOf(tracks, 1);
}
