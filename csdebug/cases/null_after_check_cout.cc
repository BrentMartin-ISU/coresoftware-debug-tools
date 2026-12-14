// A pointer checked against nullptr, the problem printed with std::cout (the usual PHWHERE message), and then used
// anyway: the missing return.
#include <iostream>

struct Track
{
  int crossing = 0;
};

int crossingOf(const Track *track)
{
  if (!track)
  {
    std::cout << "crossingOf: no track" << std::endl;
  }
  return track->crossing;
}
