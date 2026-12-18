// native-mirror — what the Windows shell gives an extension.
//
// An extension is code a copy adds from extensions/windows/ (the installer kit, say). ctrl compiles it in only
// for a store whose entry says "extensions": true, and calls the function its manifest names under "register"
// once, on the UI thread, after the window exists and before the page loads:
//
//   void MyExtensionRegister() {
//     mirror::RegisterOp("thing.do", [](const mirror::json::Value& args, mirror::Reply reply) {
//       reply.Ok(mirror::json::Value::Object().Set("done", true));
//     });
//     mirror::RegisterAbility("thing");
//   }
//
// Handlers run on the UI thread. A Reply and Emit may be used from any thread; Post runs work back on the UI thread.

#pragma once

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

#include <atomic>
#include <functional>
#include <memory>
#include <string>

#include "mirror_json.h"

namespace mirror {

// The error codes of the channel (CONTRACT.md, section 1).
namespace error {
constexpr char kBadRequest[] = "bad_request";
constexpr char kUnknownOp[] = "unknown_op";
constexpr char kBusy[] = "busy";
constexpr char kDenied[] = "denied";            // the user said no
constexpr char kUnavailable[] = "unavailable";  // this build cannot
constexpr char kFailed[] = "failed";            // with a message saying what
constexpr char kUpdateRequired[] = "update_required";
}  // namespace error

// The answer to one request. Copies share it; the first Ok or Fail wins and the rest are ignored.
class Reply {
 public:
  struct State {
    int64_t id = 0;
    uint64_t generation = 0;
    std::atomic<bool> answered{false};
  };
  explicit Reply(std::shared_ptr<State> state) : state_(std::move(state)) {}

  // {"id", "ok": true, "data": data}
  void Ok(json::Value data = json::Value::Object()) const;
  // {"id", "ok": false, "error": {"code", "message"}}
  void Fail(const char* code, const std::string& message) const;

 private:
  std::shared_ptr<State> state_;
};

using OpHandler = std::function<void(const json::Value& args, Reply reply)>;

// Answers requests for `op` ([a-z_.]{1,48}). One handler per op; "hello" is the shell's own.
void RegisterOp(const char* op, OpHandler handler);

// Adds an ability to the list "hello" answers with.
void RegisterAbility(const char* ability);

// Sends {"event": event, "data": data} to the page. Any thread.
void Emit(const char* event, json::Value data);

// Runs `task` on the UI thread, soon. Any thread.
void Post(std::function<void()> task);

// The main window, for dialogs.
HWND Window();

// Hides or shows the page. A hidden page keeps its state.
void SetPageVisible(bool visible);

// The app.json field this extension reads ("installer", ...), or nullptr when the build has none.
const json::Value* Config(const char* field);

// The store this build was made for: a stores.json id, or "direct".
std::string Store();

// True for a `dev` build: http allowed, inspector on. False for every release.
bool DevBuild();

// What hello answers as "build" (app.json version_code) and "abis" (what this machine runs, best first).
int64_t Build();
json::Value Abis();

// app.json's id, and the app's own per-user folder: %LOCALAPPDATA%\<id>.
std::wstring AppId();
std::wstring DataDirectory();

// UTF-16 and UTF-8.
std::string Utf8(const std::wstring& text);
std::wstring Wide(const std::string& text);

}  // namespace mirror
