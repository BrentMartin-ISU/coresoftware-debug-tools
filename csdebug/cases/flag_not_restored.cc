// Rebuilds TpcClusterizer.cc:1615: alignment is switched off while clustering and switched back on at the end, but
// the early return for a skipped laser event leaves it off for the next module.
struct Geometry
{
  bool aligned = true;
};

int clusterize(Geometry &geometry, bool laserEvent)
{
  geometry.aligned = false;  // raw positions while clustering
  if (laserEvent)
  {
    return 0;
  }
  geometry.aligned = true;
  return 1;
}
