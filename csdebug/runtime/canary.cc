// The canary, loaded first in every runtime-analyzer run. Its one runtime error, reported from this file the moment
// the library loads, proves that the UBSan checks and their log are active in that run. Built with the pass's flags.
// No includes (__INT_MAX__ is the compiler's own), so it builds wherever the pass's g++ runs.

namespace
{
  volatile int csdebug_canary_value = __INT_MAX__;

  __attribute__((constructor)) void csdebug_canary()
  {
    int value = csdebug_canary_value;
    value += 1;  // signed overflow: the known runtime error
    csdebug_canary_value = value;
  }
}  // namespace
