// A stand-in plugin DLL for crash_guard_test: only its crash guard.
#include "crash_guard.h"

extern "C" __declspec(dllexport) void Start(const D2RL::PluginContext* context) noexcept {
	plog::Init(context, "crash-guard-test");
	crash_guard::Install("test", 0);
}

extern "C" __declspec(dllexport) void Stop() noexcept {
	crash_guard::Remove();
}
