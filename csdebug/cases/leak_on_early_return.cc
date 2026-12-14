// An allocation deleted on one branch only: the early return leaks it.
struct Cluster
{
  float energy = 0;
};

float energyOf(bool skip)
{
  auto *cluster = new Cluster;
  if (skip)
  {
    return 0;
  }
  float energy = cluster->energy;
  delete cluster;
  return energy;
}
