// The handler csdebug_assert.h calls for a failed libstdc++ assertion: one report per call site, in UBSan's format
// (so the runtime-error count and the report parser read it), to $CSDEBUG_ASSERT_LOG (the run folder's ubsan.assert)
// or stderr; then it returns and the program goes on. Every checked package links it (LIBS), so it is loaded with them.
//
// Frames come from backtrace() and are named by UBSan's symbolizer. A library loaded after the symbolizer started
// (every package library) keeps "<null>" and its (module+offset): addr2line -f -C -i -e <module> <offset - 1> names it,
// inlined callers included. The report's own file:line is the libstdc++ header's (array:208); the line in the package
// is the first frame inside it.

#include <execinfo.h>

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <set>
#include <utility>

extern "C" void __sanitizer_symbolize_pc(void* pc, const char* fmt, char* out_buf, std::size_t out_buf_size);

extern "C" void csdebug_assert_fail(const char* file, int line, const char* function, const char* condition) noexcept
{
  static std::mutex mutex;
  static std::set<std::pair<std::uintptr_t, std::uintptr_t>> seen;
  void* frames[64];
  const int n = backtrace(frames, 64);
  std::lock_guard<std::mutex> lock(mutex);
  // frame 0 is this function. The key is the next two return addresses: with the accessor inlined (-O1 and up) that is
  // the call site and its caller; with it out of line (-O0) the accessor and the call site, so two call sites through
  // one accessor stay two reports. A site reached from two callers may report twice; the report parser folds those.
  if (n < 2)
  {
    return;
  }
  const auto site = std::make_pair(reinterpret_cast<std::uintptr_t>(frames[1]),
                                   n > 2 ? reinterpret_cast<std::uintptr_t>(frames[2]) : std::uintptr_t{0});
  if (!seen.insert(site).second)
  {
    return;
  }
  FILE* out = stderr;
  if (const char* path = std::getenv("CSDEBUG_ASSERT_LOG"))
  {
    if (FILE* f = std::fopen(path, "a"))
    {
      out = f;
    }
  }
  std::fprintf(out, "%s:%d:1: runtime error: libstdc++ assertion '%s' failed in %s\n", file, line, condition, function);
  for (int i = 1; i < n; ++i)
  {
    char where[2048];
    __sanitizer_symbolize_pc(static_cast<char*>(frames[i]) - 1, "%p in %f %L", where, sizeof where);
    std::fprintf(out, "    #%d %s\n", i - 1, where);
  }
  std::fprintf(out, "\n");
  if (out != stderr)
  {
    std::fclose(out);
  }
}
