// A value set on one branch only, then returned. Set through a pointer so the compiler's own warning (an error
// under -Werror) does not stop the file before the analyzer sees it.
static void fill(int *charge, bool positive)
{
  if (positive)
  {
    *charge = 1;
  }
}

int chargeOf(bool positive)
{
  int charge;
  fill(&charge, positive);
  return charge;
}
