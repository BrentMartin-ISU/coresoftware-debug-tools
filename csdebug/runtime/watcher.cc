// The watcher: a Fun4All module, registered ahead of an unedited macro's own, that records the run in
// $CSDEBUG_WATCH_FILE: events, modules with their class, those that took time, and every library loaded
// (csdebug/full/watch.py reads it). It must never change or stop the run it watches. Built with the pass's flags.

#include <fun4all/Fun4AllReturnCodes.h>
#include <fun4all/Fun4AllServer.h>
#include <fun4all/SubsysReco.h>

#include <cxxabi.h>

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <set>
#include <string>
#include <typeinfo>

namespace
{
  std::string class_name(const SubsysReco &reco)
  {
    int status = 0;
    char *name = abi::__cxa_demangle(typeid(reco).name(), nullptr, nullptr, &status);
    std::string out = name ? name : "?";
    std::free(name);
    return out;
  }

  class CsdebugWatcher : public SubsysReco
  {
   public:
    CsdebugWatcher()
      : SubsysReco("CSDEBUG_WATCHER")
    {
    }

    // written often at the start and then now and again: a run that dies never reaches End()
    int process_event(PHCompositeNode * /*topNode*/) override
    {
      ++m_events;
      if (m_events <= 10 || m_events % 10 == 0) write(false);
      return Fun4AllReturnCodes::EVENT_OK;
    }

    int End(PHCompositeNode * /*topNode*/) override
    {
      write(true);
      return 0;
    }

    int ResetEvent(PHCompositeNode * /*topNode*/) override { return 0; }

   private:
    // the whole file, then renamed over the last one: a job killed mid-write leaves the last whole one
    void write(bool end) const
    {
      try
      {
        const char *path = std::getenv("CSDEBUG_WATCH_FILE");
        if (!path) return;
        const std::string part = std::string(path) + ".part";
        std::ofstream out(part);
        out << "CSDEBUG_EVENTS " << m_events << "\n";
        Fun4AllServer *se = Fun4AllServer::instance();
        for (auto it = se->timer_begin(); it != se->timer_end(); ++it)
        {
          // a timer is <module>_<top node>, and both may hold "_": the longest start that names a module is it
          std::string module = it->first;
          const SubsysReco *reco = nullptr;
          for (auto cut = module.rfind('_'); !reco && cut != std::string::npos; cut = module.rfind('_'))
          {
            module.resize(cut);
            reco = se->getSubsysReco(module);
          }
          if (!reco || module == Name()) continue;
          const std::string cls = class_name(*reco);
          out << "CSDEBUG_MODULE " << module << " " << cls << "\n";
          if (it->second.get_accumulated_time() > 0) out << "CSDEBUG_RAN " << module << " " << cls << "\n";
        }
        std::ifstream maps("/proc/self/maps");
        std::set<std::string> libs;
        std::string line;
        while (std::getline(maps, line))
        {
          const auto slash = line.find('/');
          if (slash != std::string::npos && line.find(".so", slash) != std::string::npos) libs.insert(line.substr(slash));
        }
        for (const auto &lib : libs) out << "CSDEBUG_LIB " << lib << "\n";
        if (end) out << "CSDEBUG_END\n";
        out.close();
        if (out) std::rename(part.c_str(), path);  // a write cut short (a full disk) keeps the last whole file
      }
      catch (...)  // the record is lost, never the run
      {
      }
    }

    int m_events = 0;
  };
}  // namespace

extern "C" void csdebug_watch()
{
  Fun4AllServer::instance()->registerSubsystem(new CsdebugWatcher());  // the server owns and deletes it
}
