// The handler csdebug_assert.h calls for a failed libstdc++ assertion: one report per call site, in UBSan's format
// (so the runtime-error count and the report parser read it), appended to $CSDEBUG_ASSERT_LOG (the run folder's
// ubsan.assert); then it returns and the program goes on. Every checked package links it (LIBS), so it is loaded with
// them.
//
// A report is built whole, then written with one open, write, fsync and close. If any step fails (no folder, a full
// disk or quota, which can show only at fsync) the file is cut back to its size before the write, so no half report
// stays, and the whole report goes to stderr instead (root.log, which the run summary also reads). With no
// CSDEBUG_ASSERT_LOG, stderr. A pthread mutex, not std::mutex: the stack's GCC <mutex> doesn't compile against a newer
// glibc, and this lets the handler be built and tried on such a machine.
//
// Frames come from backtrace() and are named by UBSan's symbolizer, functions inlined into a frame included, so the
// first frame in a package is the line of the bad read. UBSan names nothing before its own first report (in a chain,
// the canary's): until then a frame is "<null>" and its (module+offset), which addr2line -f -C -i -e <module>
// <offset - 1> names. The report's own file:line is the libstdc++ header's (array:208).

#include <execinfo.h>
#include <fcntl.h>
#include <pthread.h>
#include <sys/types.h>
#include <unistd.h>

#include <cerrno>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <set>
#include <string>
#include <utility>

extern "C" void __sanitizer_symbolize_pc(void* pc, const char* fmt, char* out_buf, std::size_t out_buf_size);

namespace
{
void append(std::string& text, const char* format, ...)
{
  va_list args;
  va_start(args, format);
  va_list again;
  va_copy(again, args);
  const int n = std::vsnprintf(nullptr, 0, format, args);
  va_end(args);
  if (n > 0)
  {
    const std::size_t old = text.size();
    text.resize(old + static_cast<std::size_t>(n) + 1);
    std::vsnprintf(&text[old], static_cast<std::size_t>(n) + 1, format, again);
    text.resize(old + static_cast<std::size_t>(n));
  }
  va_end(again);
}

bool write_all(int fd, const char* data, std::size_t size)
{
  while (size > 0)
  {
    const ssize_t n = ::write(fd, data, size);
    if (n < 0)
    {
      if (errno == EINTR)
      {
        continue;
      }
      return false;
    }
    data += n;
    size -= static_cast<std::size_t>(n);
  }
  return true;
}

// true when the whole text is in the file; otherwise the file is cut back (best effort) and it is false
bool append_to_file(const char* path, const std::string& text)
{
  const int fd = ::open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
  if (fd < 0)
  {
    return false;
  }
  const off_t before = ::lseek(fd, 0, SEEK_END);
  bool ok = write_all(fd, text.data(), text.size());
  // a file system that can't sync (EINVAL, EROFS, ENOTSUP) is not a failed write
  if (ok && ::fsync(fd) != 0 && errno != EINVAL && errno != EROFS && errno != ENOTSUP)
  {
    ok = false;
  }
  if (::close(fd) != 0)
  {
    ok = false;
  }
  if (!ok && before >= 0)
  {
    (void) ::truncate(path, before);
  }
  return ok;
}

pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
}  // namespace

extern "C" void csdebug_assert_fail(const char* file, int line, const char* function, const char* condition) noexcept
{
  static std::set<std::pair<std::uintptr_t, std::uintptr_t>> seen;
  void* frames[64];
  const int n = backtrace(frames, 64);
  // frame 0 is this function. The key is the next two return addresses: with the accessor inlined (-O1 and up) that is
  // the call site and its caller; with it out of line (-O0) the accessor and the call site, so two call sites through
  // one accessor stay two reports. A site reached from two callers may report twice; the report parser folds those.
  if (n < 2)
  {
    return;
  }
  const auto site = std::make_pair(reinterpret_cast<std::uintptr_t>(frames[1]),
                                   n > 2 ? reinterpret_cast<std::uintptr_t>(frames[2]) : std::uintptr_t{0});
  pthread_mutex_lock(&mutex);
  // the site is remembered only once a write succeeded, so a report that was never written is tried again at the next hit
  if (seen.count(site) == 0)
  {
    std::string text;
    append(text, "%s:%d:1: runtime error: libstdc++ assertion '%s' failed in %s\n", file, line, condition, function);
    int number = 0;
    for (int i = 1; i < n; ++i)
    {
      // one string per function inlined at this address, innermost first, then an empty string
      char where[8192] = {};
      __sanitizer_symbolize_pc(static_cast<char*>(frames[i]) - 1, "%p in %f %L", where, sizeof where);
      for (const char* one = where; one < where + sizeof where && *one != '\0'; one += std::strlen(one) + 1)
      {
        append(text, "    #%d %s\n", number++, one);
      }
    }
    append(text, "\n");
    const char* path = std::getenv("CSDEBUG_ASSERT_LOG");
    bool written = path != nullptr && append_to_file(path, text);
    if (!written)
    {
      written = std::fwrite(text.data(), 1, text.size(), stderr) == text.size() && std::fflush(stderr) == 0;
    }
    if (written)
    {
      seen.insert(site);
    }
  }
  pthread_mutex_unlock(&mutex);
}
