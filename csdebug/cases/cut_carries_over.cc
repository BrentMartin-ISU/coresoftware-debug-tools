// Rebuilds PHSimpleVertexFinder: a crossing with no track pairs loosens the DCA cut, and every later crossing in the
// event keeps the loose cut, because it is reset only at the next event.
#include <vector>

int countPairs(const std::vector<std::vector<double>> &crossings)
{
  double cut = 0.05;
  int found = 0;
  for (const auto &dcas : crossings)
  {
    int pairs = 0;
    for (double d : dcas)
    {
      pairs += (d < cut) ? 1 : 0;
    }
    if (pairs == 0)
    {
      cut = 0.15;  // meant for this crossing only
      for (double d : dcas)
      {
        pairs += (d < cut) ? 1 : 0;
      }
    }
    found += pairs;
  }
  return found;
}
