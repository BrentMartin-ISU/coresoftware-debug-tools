// Rebuilds PID on intermediates: the PID filter is applied to every particle, so a valid K+ intermediate is
// rejected. Nothing here is wrong to a checker; only the intent says intermediates should skip the filter.
#include <string>

static bool pidAccepts(const std::string &name) { return name == "pi+" || name == "pi-"; }

bool keepCandidate(const std::string &name, bool isIntermediate)
{
  (void) isIntermediate;  // the bug: an intermediate should skip the PID filter
  return pidAccepts(name);
}
