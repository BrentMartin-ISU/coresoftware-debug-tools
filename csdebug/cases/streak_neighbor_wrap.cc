// Rebuilds StreakSidebandFilter.cc:83: below phi bin 0 the lower neighbour is size(), one past the end of the row,
// where size() - 1 was needed. In the last eta row the read leaves the map.
#include <cstddef>
#include <vector>

float lowerNeighbour(const std::vector<std::vector<float>> &towers, std::size_t eta, std::size_t phi)
{
  auto down = [&towers](std::size_t p) { return (p == 0) ? towers.front().size() : (p - 1); };
  return towers[eta][down(phi)];
}

float streakAtPhiZero()
{
  std::vector<std::vector<float>> towers(24, std::vector<float>(64, 0.F));
  return lowerNeighbour(towers, 23, 0);  // reads towers[23][64]
}
