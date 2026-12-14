// A helper that can return nullptr (like findNode::getClass), its result used unchecked.
#include <map>

struct Track
{
  int crossing = 0;
};

static Track *find(std::map<int, Track *> &tracks, int key)
{
  auto it = tracks.find(key);
  return it == tracks.end() ? nullptr : it->second;
}

int crossingOf(std::map<int, Track *> &tracks, int key)
{
  Track *track = find(tracks, key);
  return track->crossing;
}
