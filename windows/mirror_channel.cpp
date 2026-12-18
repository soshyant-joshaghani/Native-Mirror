// native-mirror — the secure channel between the page and the Windows shell (CONTRACT.md, section 1).
//
// The page sends JSON texts with window.chrome.webview.postMessage(text) and hears answers and events with
// window.chrome.webview.addEventListener('message', e => e.data), the data a string. mirror.cpp passes on only
// messages of the top-level document whose origin is exactly the build's; this file reads them without trusting
// them: a message over 64 KiB is dropped unread, at most 30 requests a second are served and the rest answered
// "busy", "hello" is answered here, and every other op goes to the extension that registered it.

#include "mirror_channel.h"

#include <shlobj.h>
#include <wrl.h>

#include <cwctype>
#include <map>
#include <set>
#include <vector>

#include "mirror_config.h"
#include "mirror_extension.h"

// Written by ctrl for each build: calls the "register" function of every extension compiled in, or nothing.
void MirrorRegisterExtensions();

using Microsoft::WRL::ComPtr;

namespace mirror {
namespace {

constexpr int kProtocol = 1;
constexpr size_t kMaxMessageBytes = 64 * 1024;
constexpr int kMaxPerSecond = 30;
constexpr int64_t kMaxId = int64_t{1} << 31;

HWND g_window = nullptr;
ComPtr<ICoreWebView2Controller> g_controller;
ComPtr<ICoreWebView2> g_webview;
uint64_t g_generation = 1;
std::map<std::string, OpHandler> g_ops;
std::set<std::string> g_abilities;
ULONGLONG g_served[kMaxPerSecond] = {};
int g_next_served = 0;
json::Value g_config;

bool ValidOp(const std::string& op) {
  if (op.empty() || op.size() > 48) return false;
  for (const char ch : op) {
    if (!((ch >= 'a' && ch <= 'z') || ch == '_' || ch == '.')) return false;
  }
  return true;
}

// At most kMaxPerSecond requests in any second: the one that many requests ago must be a second old.
bool Admit() {
  const ULONGLONG now = GetTickCount64();
  ULONGLONG& oldest = g_served[g_next_served];
  if (oldest != 0 && now - oldest < 1000) return false;
  oldest = now;
  g_next_served = (g_next_served + 1) % kMaxPerSecond;
  return true;
}

// UI thread. `generation` 0 means "whatever document is there now" (events).
void SendToPage(const std::string& text, uint64_t generation) {
  if (!g_webview || (generation != 0 && generation != g_generation)) return;
  // PostWebMessageAsString has no target origin of its own, so the shell checks what the window shows.
  LPWSTR source = nullptr;
  if (FAILED(g_webview->get_Source(&source)) || !source) return;
  const bool ours = channel::IsBuildOrigin(source);
  CoTaskMemFree(source);
  if (!ours) return;
  g_webview->PostWebMessageAsString(Wide(text).c_str());
}

}  // namespace

json::Value Abis() {
  json::Value out = json::Value::Array();
  USHORT process = 0;
  USHORT native = 0;
  if (IsWow64Process2(GetCurrentProcess(), &process, &native)) {
    if (native == IMAGE_FILE_MACHINE_ARM64) {
      out.Push("arm64");
      out.Push("x86_64");  // Windows 11 on Arm runs x64 programs too
    } else if (native == IMAGE_FILE_MACHINE_AMD64) {
      out.Push("x86_64");
    } else if (native == IMAGE_FILE_MACHINE_I386) {
      out.Push("x86");
    }
  }
  return out;
}

int64_t Build() { return static_cast<int64_t>(MIRROR_VERSION_CODE); }

namespace {

json::Value Hello() {
  json::Value abilities = json::Value::Array();
  for (const std::string& ability : g_abilities) abilities.Push(ability);
  json::Value data = json::Value::Object();
  data.Set("kit", MIRROR_KIT_VERSION)
      .Set("protocol", kProtocol)
      .Set("app", Utf8(MIRROR_VERSION_W))
      .Set("build", Build())
      .Set("store", Store())
      .Set("platform", "windows")
      .Set("abilities", std::move(abilities))
      .Set("abis", Abis());
  return data;
}

}  // namespace

// --- what extensions see -----------------------------------------------------------------------------------

void Reply::Ok(json::Value data) const {
  if (state_->answered.exchange(true)) return;
  json::Value envelope = json::Value::Object();
  envelope.Set("id", state_->id).Set("ok", true).Set("data", std::move(data));
  const uint64_t generation = state_->generation;
  Post([text = envelope.Dump(), generation] { SendToPage(text, generation); });
}

void Reply::Fail(const char* code, const std::string& message) const {
  if (state_->answered.exchange(true)) return;
  json::Value envelope = json::Value::Object();
  envelope.Set("id", state_->id)
      .Set("ok", false)
      .Set("error", json::Value::Object().Set("code", code).Set("message", message));
  const uint64_t generation = state_->generation;
  Post([text = envelope.Dump(), generation] { SendToPage(text, generation); });
}

void RegisterOp(const char* op, OpHandler handler) {
  const std::string name(op);
  if (!ValidOp(name) || name == "hello" || g_ops.count(name)) {
    MessageBoxW(nullptr, Wide("An extension registered the op \"" + name + "\" twice, or a bad name.").c_str(),
                MIRROR_APP_NAME_W, MB_OK | MB_ICONERROR);
    ExitProcess(1);
  }
  g_ops[name] = std::move(handler);
}

void RegisterAbility(const char* ability) { g_abilities.insert(ability); }

void Emit(const char* event, json::Value data) {
  json::Value envelope = json::Value::Object();
  envelope.Set("event", event).Set("data", std::move(data));
  Post([text = envelope.Dump()] { SendToPage(text, 0); });
}

void Post(std::function<void()> task) {
  auto* boxed = new std::function<void()>(std::move(task));
  if (!g_window || !PostMessageW(g_window, channel::kPostedTask, 0, reinterpret_cast<LPARAM>(boxed))) {
    delete boxed;  // the window is gone: there is nobody left to do it for
  }
}

HWND Window() { return g_window; }

void SetPageVisible(bool visible) {
  if (g_controller) g_controller->put_IsVisible(visible ? TRUE : FALSE);
}

const json::Value* Config(const char* field) { return g_config.Find(field); }

std::string Store() { return MIRROR_STORE; }

bool DevBuild() { return MIRROR_DEV_BUILD != 0; }

std::wstring AppId() { return MIRROR_APP_ID_W; }

std::wstring DataDirectory() {
  PWSTR base = nullptr;
  std::wstring out;
  if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_LocalAppData, 0, nullptr, &base))) out.assign(base);
  CoTaskMemFree(base);
  return out + L"\\" + MIRROR_APP_ID_W;
}

std::string Utf8(const std::wstring& text) {
  if (text.empty()) return {};
  const int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0,
                                       nullptr, nullptr);
  std::string out(size, '\0');
  WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), size, nullptr, nullptr);
  return out;
}

std::wstring Wide(const std::string& text) {
  if (text.empty()) return {};
  const int size = MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
  std::wstring out(size, L'\0');
  MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), size);
  return out;
}

// --- what the window drives --------------------------------------------------------------------------------

namespace channel {

void Start(HWND window) {
  g_window = window;
  // ctrl wrote this from app.json for the extensions compiled in, so it parses; an empty object otherwise.
  if (!json::Parse(MIRROR_EXTENSION_CONFIG, &g_config) || !g_config.IsObject()) g_config = json::Value::Object();
  MirrorRegisterExtensions();
}

void Attach(ICoreWebView2Controller* controller, ICoreWebView2* webview) {
  g_controller = controller;
  g_webview = webview;
}

void Detach() {
  g_webview.Reset();
  g_controller.Reset();
}

void DocumentChanged() { ++g_generation; }

void Receive(const std::wstring& text) {
  // Each UTF-16 unit is at least one UTF-8 byte, so the cheap test first.
  if (text.size() > kMaxMessageBytes) return;
  const std::string utf8 = Utf8(text);
  if (utf8.size() > kMaxMessageBytes) return;

  json::Value message;
  if (!json::Parse(utf8, &message) || !message.IsObject()) return;
  // Without a usable id there is nothing to answer to.
  const json::Value* raw_id = message.Find("id");
  int64_t id = 0;
  if (!raw_id || !raw_id->AsInteger(&id) || id < 1 || id > kMaxId) return;

  auto state = std::make_shared<Reply::State>();
  state->id = id;
  state->generation = g_generation;
  const Reply reply(state);
  if (!Admit()) {
    reply.Fail(error::kBusy, "too many requests");
    return;
  }

  for (const auto& member : message.Members()) {
    if (member.first != "id" && member.first != "op" && member.first != "args") {
      reply.Fail(error::kBadRequest, "unknown field " + member.first);
      return;
    }
  }
  const json::Value* op = message.Find("op");
  if (!op || !op->IsString() || !ValidOp(op->AsString())) {
    reply.Fail(error::kBadRequest, "op is [a-z_.]{1,48}");
    return;
  }
  const json::Value* args = message.Find("args");
  const json::Value empty = json::Value::Object();
  if (args && !args->IsObject()) {
    reply.Fail(error::kBadRequest, "args is an object");
    return;
  }
  if (op->AsString() == "hello") {
    reply.Ok(Hello());
    return;
  }
  const auto handler = g_ops.find(op->AsString());
  if (handler == g_ops.end()) {
    reply.Fail(error::kUnknownOp, "no op " + op->AsString());
    return;
  }
  handler->second(args ? *args : empty, reply);
}

std::wstring OriginOf(const std::wstring& url) {
  const size_t colon = url.find(L"://");
  if (colon == std::wstring::npos || colon == 0) return L"";
  std::wstring scheme = url.substr(0, colon);
  for (auto& ch : scheme) ch = static_cast<wchar_t>(towlower(ch));
  const size_t start = colon + 3;
  size_t end = url.size();
  for (size_t i = start; i < url.size(); ++i) {
    if (url[i] == L'/' || url[i] == L'?' || url[i] == L'#') { end = i; break; }
  }
  std::wstring authority = url.substr(start, end - start);
  const size_t at = authority.rfind(L'@');
  if (at != std::wstring::npos) authority = authority.substr(at + 1);
  std::wstring host = authority;
  std::wstring port;
  const size_t bracket = authority.find(L']');
  const size_t port_colon = authority.find(L':', bracket == std::wstring::npos ? 0 : bracket);
  if (port_colon != std::wstring::npos) {
    host = authority.substr(0, port_colon);
    port = authority.substr(port_colon + 1);
  }
  if (host.empty()) return L"";
  for (auto& ch : host) ch = static_cast<wchar_t>(towlower(ch));
  if ((scheme == L"https" && port == L"443") || (scheme == L"http" && port == L"80")) port.clear();
  return scheme + L"://" + host + (port.empty() ? L"" : L":" + port);
}

bool IsBuildOrigin(const std::wstring& url) {
  const std::wstring origin = OriginOf(url);
  return !origin.empty() && origin == MIRROR_ORIGIN_W;
}

void RunPosted(LPARAM task) {
  std::unique_ptr<std::function<void()>> boxed(reinterpret_cast<std::function<void()>*>(task));
  (*boxed)();
}

}  // namespace channel
}  // namespace mirror
