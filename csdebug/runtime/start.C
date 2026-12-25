// Run ahead of an unedited macro (root.exe ... start.C macro.C): loads the canary, then the watcher, and registers it.
// A run that can't be watched stops here, with status 3.

#include <TSystem.h>

#include <iostream>

void start()
{
  for (const char *name : {"CSDEBUG_CANARY", "CSDEBUG_WATCHER"})
  {
    const char *lib = gSystem->Getenv(name);
    if (!lib || gSystem->Load(lib) < 0)
    {
      std::cout << "CSDEBUG_ERROR cannot load " << name << " " << (lib ? lib : "(not set)") << std::endl;
      gSystem->Exit(3);
      return;
    }
  }
  const auto watch = gSystem->DynFindSymbol("*", "csdebug_watch");
  if (!watch)
  {
    std::cout << "CSDEBUG_ERROR no csdebug_watch in " << gSystem->Getenv("CSDEBUG_WATCHER") << std::endl;
    gSystem->Exit(3);
    return;
  }
  watch();
}
