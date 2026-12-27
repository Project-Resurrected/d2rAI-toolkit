// The crash guard's stop: a plugin DLL must not go while the guard's writer or an exception callback still runs in it.
#include <D2RLPlugin/api.h>

#include <windows.h>

#include <atomic>
#include <cstdio>
#include <cstring>

namespace {

int g_failures = 0;
std::atomic<int> g_faultLines {0};
std::atomic<bool> g_stall {false};
HANDLE g_inLog = CreateEventW(nullptr, FALSE, FALSE, nullptr);
HANDLE g_release = CreateEventW(nullptr, TRUE, FALSE, nullptr);

void Check(bool ok, const char* what) {
	std::printf("%s: %s\n", ok ? "ok  " : "FAIL", what);
	std::fflush(stdout);
	g_failures += ok ? 0 : 1;
}

// The loader's log: runs on the guard's writer thread, and returns into the plugin DLL.
void OnError(const D2RL::PluginContext*, const char* line) noexcept {
	if (std::strstr(line, "FAULT") == nullptr) return;
	++g_faultLines;
	SetEvent(g_inLog);
	if (g_stall) WaitForSingleObject(g_release, INFINITE);
}
void OnOther(const D2RL::PluginContext*, const char*) noexcept {}

auto WINAPI Faulting(LPVOID address) noexcept -> DWORD {
	__try {
		*static_cast<volatile int*>(address) = 1;
	} __except (EXCEPTION_EXECUTE_HANDLER) {
	}
	return 0;
}

// A new address each time: the guard logs a repeat only once a minute.
auto Fault() noexcept -> HANDLE {
	static uintptr_t address = 0x100;
	address += 0x10;
	return CreateThread(nullptr, 0, Faulting, reinterpret_cast<LPVOID>(address), 0, nullptr);
}

std::atomic<bool> g_hammer {false};
auto WINAPI Hammering(LPVOID seed) noexcept -> DWORD {
	auto address = reinterpret_cast<uintptr_t>(seed);
	while (g_hammer) {
		address = 0x100 + (address * 1103515245 + 12345) % 0xfe00;
		Faulting(reinterpret_cast<LPVOID>(address));
	}
	return 0;
}

struct Plugin {
	HMODULE dll;
	void (*start)(const D2RL::PluginContext*) noexcept;
	void (*stop)() noexcept;
	explicit Plugin(const char* path) : dll(LoadLibraryA(path)) {
		start = reinterpret_cast<decltype(start)>(reinterpret_cast<void*>(GetProcAddress(dll, "Start")));
		stop = reinterpret_cast<decltype(stop)>(reinterpret_cast<void*>(GetProcAddress(dll, "Stop")));
	}
};

auto Loaded(const char* path) noexcept -> bool { return GetModuleHandleA(path) != nullptr; }

}  // namespace

int main(int argc, char** argv) {
	if (argc < 2) return 2;
	const char* path = argv[1];
	D2RL::PluginApi api {};
	api.apiSize = sizeof(api);
	api.logInfo = OnOther;
	api.logWarn = OnOther;
	api.logError = OnError;
	D2RL::PluginContext context {};
	context.contextSize = sizeof(context);
	context.api = &api;

	{
		Plugin plugin(path);
		for (int run = 1; run <= 2; ++run) {
			plugin.start(&context);
			const HANDLE thread = Fault();
			Check(WaitForSingleObject(thread, 5000) == WAIT_OBJECT_0 && g_faultLines == run,
			      run == 1 ? "a fault is logged" : "and again after a stop and a new start");
			CloseHandle(thread);
			plugin.stop();
		}
		FreeLibrary(plugin.dll);
		Check(!Loaded(path), "a stopped guard lets its DLL unload");
	}
	{
		// Windows goes on calling a removed handler until every call that had started is back, so a stop that does not
		// wait for that lets the DLL go under a running call: this process then dies here.
		std::printf("faults on four threads while the DLL comes and goes...\n");
		std::fflush(stdout);
		g_hammer = true;
		HANDLE threads[4];
		for (uintptr_t i = 0; i < 4; ++i) threads[i] = CreateThread(nullptr, 0, Hammering, reinterpret_cast<LPVOID>(i + 1), 0, nullptr);
		int rounds = 0;
		for (const ULONGLONG end = GetTickCount64() + 2000; GetTickCount64() < end; ++rounds) {
			Plugin plugin(path);
			plugin.start(&context);
			Sleep(static_cast<DWORD>(rounds % 4));
			plugin.stop();
			FreeLibrary(plugin.dll);
		}
		g_hammer = false;
		Check(WaitForMultipleObjects(4, threads, TRUE, 10000) == WAIT_OBJECT_0 && rounds > 0, "and nothing ran in unloaded code");
		for (const HANDLE thread : threads) CloseHandle(thread);
	}
	{
		Plugin plugin(path);
		plugin.start(&context);
		ResetEvent(g_inLog);  // set by the faults above
		g_stall = true;
		const HANDLE thread = Fault();
		Check(WaitForSingleObject(g_inLog, 5000) == WAIT_OBJECT_0, "the writer is stuck in the log");
		const ULONGLONG began = GetTickCount64();
		plugin.stop();
		const ULONGLONG took = GetTickCount64() - began;
		Check(took >= 500 && took < 5000, "the stop waits for the writer, but not for ever");
		FreeLibrary(plugin.dll);
		const bool kept = Loaded(path);
		Check(kept, "the DLL stays while the writer still runs in it");
		if (!kept) return 1;  // releasing the writer now would run unloaded code
		SetEvent(g_release);
		g_stall = false;
		Check(WaitForSingleObject(thread, 5000) == WAIT_OBJECT_0, "the faulting thread goes on");
		CloseHandle(thread);
		plugin.start(&context);
		const int before = g_faultLines;
		const HANDLE next = Fault();
		Check(WaitForSingleObject(next, 5000) == WAIT_OBJECT_0 && g_faultLines == before + 1, "a new start works once the writer is free");
		CloseHandle(next);
		plugin.stop();
	}
	return g_failures == 0 ? 0 : 1;
}
