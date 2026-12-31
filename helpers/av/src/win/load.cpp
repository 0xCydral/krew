// How busy the computer is, for notes.hpp.
#include "../os.hpp"

#include "win.hpp"

#include <algorithm>
#include <map>
#include <mutex>
#include <string>
#include <vector>

#include <dxgi1_6.h>
#include <pdh.h>
#include <pdhmsg.h>

namespace {

const IID kFactory6 = {0xc1b6694f, 0xff09, 0x44a9, {0xb0, 0x3c, 0x77, 0x90, 0x0a, 0x0a, 0x1d, 0x17}};
const IID kAdapter1 = {0x29038f61, 0x3839, 0x4626, {0x91, 0xfd, 0x08, 0x68, 0x79, 0x01, 0x1a, 0x05}};

template <class... T>
std::string text(const char* format, T... more)
{
    char b[300];
    snprintf(b, sizeof b, format, more...);
    return b;
}

uint64_t ticks(FILETIME f) { return uint64_t(f.dwHighDateTime) << 32 | f.dwLowDateTime; }

uint64_t used_by(HANDLE process)
{
    FILETIME a, b, kernel, user;
    return process && GetProcessTimes(process, &a, &b, &kernel, &user) ? ticks(kernel) + ticks(user) : 0;
}

// What the Task Manager shows of graphics cards, from the same counters. Its library is only loaded once a screen is shown.
class Engines {
  public:
    Engines()
    {
        auto dll = LoadLibraryExW(L"pdh.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (!dll) return;
        auto get = [&](const char* name, auto& f) { f = reinterpret_cast<std::remove_reference_t<decltype(f)>>(reinterpret_cast<void*>(GetProcAddress(dll, name))); };
        decltype(&PdhOpenQueryW) open = nullptr;
        decltype(&PdhAddEnglishCounterW) add = nullptr;
        get("PdhOpenQueryW", open);
        get("PdhAddEnglishCounterW", add);
        get("PdhCollectQueryData", collect_);
        get("PdhGetFormattedCounterArrayW", array_);
        if (!open || !add || !collect_ || !array_ || open(nullptr, 0, &query_) != ERROR_SUCCESS) return;
        good_ = add(query_, L"\\GPU Engine(*)\\Utilization Percentage", 0, &counter_) == ERROR_SUCCESS;
    }

    std::string told()
    {
        if (!good_ || collect_(query_) != ERROR_SUCCESS) return "";
        DWORD size = 0, count = 0;
        if (array_(counter_, PDH_FMT_DOUBLE, &size, &count, nullptr) != PDH_STATUS(PDH_MORE_DATA)) return "";
        std::vector<uint64_t> room(size / 8 + 1);
        auto all = reinterpret_cast<PDH_FMT_COUNTERVALUE_ITEM_W*>(room.data());
        if (array_(counter_, PDH_FMT_DOUBLE, &size, &count, all) != ERROR_SUCCESS) return "";
        // pid_1_luid_0x00000000_0x0000ABCD_phys_0_eng_3_engtype_VideoEncode: all processes together, then the busiest engine of a kind.
        std::map<std::wstring, double> engine;
        for (DWORD i = 0; i < count; ++i) {
            std::wstring name = all[i].szName;
            auto at = name.find(L"luid_");
            if (at != std::wstring::npos && all[i].FmtValue.CStatus == ERROR_SUCCESS) engine[name.substr(at)] += all[i].FmtValue.doubleValue;
        }
        std::map<std::string, double> kind;
        for (auto& [name, v] : engine) {
            auto type = name.find(L"engtype_");
            if (type == std::wstring::npos || name.size() < 26) continue;
            auto& most = kind["card " + narrow(name.substr(18, 8)) + " " + narrow(name.substr(type + 8))];
            most = std::max(most, v);
        }
        std::string out;
        for (auto& [name, v] : kind)
            if (v >= 3) out += text(", %s %.0f %%", name.c_str(), v);
        return out;
    }

  private:
    decltype(&PdhCollectQueryData) collect_ = nullptr;
    decltype(&PdhGetFormattedCounterArrayW) array_ = nullptr;
    PDH_HQUERY query_ = nullptr;
    PDH_HCOUNTER counter_ = nullptr;
    bool good_ = false;
};

} // namespace

std::string computer_told()
{
    OSVERSIONINFOW version{};
    version.dwOSVersionInfoSize = sizeof version;
    if (auto get = reinterpret_cast<LONG(WINAPI*)(OSVERSIONINFOW*)>(reinterpret_cast<void*>(GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "RtlGetVersion")))) get(&version);
    MEMORYSTATUSEX memory{};
    memory.dwLength = sizeof memory;
    GlobalMemoryStatusEx(&memory);
    std::string out = text("Windows %lu, %lu threads, %.0f GB", version.dwBuildNumber, GetActiveProcessorCount(ALL_PROCESSOR_GROUPS), double(memory.ullTotalPhys) / (1 << 30));
    auto dll = LoadLibraryExW(L"dxgi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    auto make = dll ? reinterpret_cast<HRESULT(WINAPI*)(REFIID, void**)>(reinterpret_cast<void*>(GetProcAddress(dll, "CreateDXGIFactory1"))) : nullptr;
    Com<IDXGIFactory6> factory;
    if (!make || FAILED(make(kFactory6, factory.out_void()))) return out;
    // The window takes the one that needs the least power (pkg/ui/win/d3d12_win.c), captures the first.
    LUID window{};
    Com<IDXGIAdapter1> least;
    if (SUCCEEDED(factory->EnumAdapterByGpuPreference(0, DXGI_GPU_PREFERENCE_MINIMUM_POWER, kAdapter1, least.out_void()))) {
        DXGI_ADAPTER_DESC1 d{};
        least->GetDesc1(&d);
        window = d.AdapterLuid;
    }
    for (UINT i = 0; i < 8; ++i) {
        Com<IDXGIAdapter1> card;
        if (factory->EnumAdapters1(i, card.out()) != S_OK) break;
        DXGI_ADAPTER_DESC1 d{};
        card->GetDesc1(&d);
        if (d.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) continue;
        bool draws = d.AdapterLuid.LowPart == window.LowPart && d.AdapterLuid.HighPart == window.HighPart;
        out += text("; card %08lX %s, %.1f GB%s%s", d.AdapterLuid.LowPart, narrow(d.Description).c_str(), double(d.DedicatedVideoMemory) / (1 << 30),
                    i == 0 ? ", takes the pictures" : "", draws ? ", draws the window" : "");
        for (UINT k = 0; k < 8; ++k) {
            Com<IDXGIOutput> screen;
            if (card->EnumOutputs(k, screen.out()) != S_OK) break;
            DXGI_OUTPUT_DESC o{};
            DEVMODEW mode{};
            mode.dmSize = sizeof mode;
            if (SUCCEEDED(screen->GetDesc(&o)) && EnumDisplaySettingsW(o.DeviceName, ENUM_CURRENT_SETTINGS, &mode))
                out += text(", screen %lux%lu at %lu", mode.dmPelsWidth, mode.dmPelsHeight, mode.dmDisplayFrequency);
        }
    }
    return out;
}

std::string load_told()
{
    static std::mutex m;
    static uint64_t was_idle = 0, was_all = 0, was_us = 0, was_krew = 0;
    static HANDLE krew = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, parent_pid());
    static Engines engines;
    std::lock_guard lock(m);
    FILETIME idle, kernel, user;
    if (!GetSystemTimes(&idle, &kernel, &user)) return "";
    uint64_t i = ticks(idle), all = ticks(kernel) + ticks(user), us = used_by(GetCurrentProcess()), parent = used_by(krew);
    double part = double(std::max<uint64_t>(all - was_all, 1)) / 100;
    auto out = text("processor %.0f %%, Krew %.1f %%, its helper %.1f %%", 100 - double(i - was_idle) / part, double(parent - was_krew) / part, double(us - was_us) / part);
    was_idle = i, was_all = all, was_us = us, was_krew = parent;
    return out + engines.told();
}
