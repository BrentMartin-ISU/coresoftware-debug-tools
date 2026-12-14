// Rebuilds GlobalVertexMapv1::CopyTo: a clone is made per vertex but inserted only inside the inner loop, so a vertex
// with no sub-vertices leaks its clone. CloneMe() is declared here and defined in another file, as in coresoftware.
#include <map>
#include <vector>

struct Vertex
{
  virtual ~Vertex() = default;
  virtual Vertex *CloneMe() const;  // defined elsewhere
  std::vector<int> subs;
};

struct VertexMap
{
  void insert(Vertex *vertex) { m_map[static_cast<int>(m_map.size())] = vertex; }
  std::map<int, Vertex *> m_map;
};

void copyTo(const std::map<int, Vertex *> &from, VertexMap &to)
{
  for (const auto &it : from)
  {
    Vertex *clone = it.second->CloneMe();
    for (int sub : it.second->subs)
    {
      (void) sub;
      to.insert(clone);
    }
  }
}
