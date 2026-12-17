// Recoverable libstdc++ assertions, force-included (-include) into every C++ file of a checked package, with
// -D_GLIBCXX_ASSERTIONS. A failed check (std::array or std::vector operator[] past the end, front() on an empty
// container, ...) calls csdebug_assert_fail, which logs it with a stack trace and returns, so the run goes on, as
// UBSan does with halt_on_error=0. Plain _GLIBCXX_ASSERTIONS aborts on the first failure instead: its handler,
// std::__glibcxx_assert_fail, is declared noreturn, so it can't be replaced by one that returns; the macro that calls
// it can. c++config.h is included first and has an include guard, so this definition holds for every standard
// header after it. In a constant expression a failed check is still a compile error, as without this header.

#ifndef CSDEBUG_ASSERT_H
#define CSDEBUG_ASSERT_H

#ifdef __cplusplus

#include <bits/c++config.h>

extern "C" void csdebug_assert_fail(const char* file, int line, const char* function, const char* condition) noexcept;

#undef __glibcxx_assert
#define __glibcxx_assert(cond)                                                      \
  do                                                                                \
  {                                                                                 \
    if (__builtin_expect(!bool(cond), false))                                       \
    {                                                                               \
      if (std::__is_constant_evaluated())                                           \
        std::__glibcxx_assert_fail(__FILE__, __LINE__, __PRETTY_FUNCTION__, #cond); \
      else                                                                          \
        ::csdebug_assert_fail(__FILE__, __LINE__, __PRETTY_FUNCTION__, #cond);      \
    }                                                                               \
  } while (false)

#endif  // __cplusplus

#endif  // CSDEBUG_ASSERT_H
