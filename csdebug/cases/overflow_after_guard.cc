// Rebuilds EventEvaluator.cc:539: the guard uses > where >= was needed, so the element one past the end is written
// when the count reaches the array size.
#include <vector>

class Hits
{
 public:
  void fill(const std::vector<float> &xs)
  {
    for (float x : xs)
    {
      if (m_n > kMax)
      {
        break;
      }
      m_x[m_n] = x;
      ++m_n;
    }
  }

 private:
  static constexpr int kMax = 10;
  int m_n = 0;
  float m_x[kMax] = {};
};

void fillHits(Hits &hits, const std::vector<float> &xs) { hits.fill(xs); }
