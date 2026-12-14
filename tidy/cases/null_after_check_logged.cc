// A pointer checked against nullptr, the problem logged through a project function, and then used anyway: the
// missing return. The same bug as null_after_check_cout, without std::cout on the null branch.
struct Track
{
  int crossing = 0;
};

void logMissing(const char *what);  // defined elsewhere

int crossingOf(const Track *track)
{
  if (!track)
  {
    logMissing("track");
  }
  return track->crossing;
}
