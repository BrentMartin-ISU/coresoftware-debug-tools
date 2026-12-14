// An object read after it was deleted.
struct Vertex
{
  int id = 0;
};

int idAfterDelete()
{
  auto *vertex = new Vertex;
  delete vertex;
  return vertex->id;
}
