// native-mirror — the secure channel, as the window code (mirror.cpp) drives it.
//
// Extensions see mirror_extension.h instead. This header is the other side: the window hands the channel its
// webview, tells it when a new document starts, and passes on the page's messages it has already checked come
// from the top-level document at the build's exact origin.

#pragma once

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <objbase.h>

#include <string>

#include "WebView2.h"

namespace mirror::channel {

// The window message that carries work posted with mirror::Post. Its LPARAM goes to RunPosted.
constexpr UINT kPostedTask = WM_APP + 2;

// Once the window exists: remember it, then let the build's extensions register their ops.
void Start(HWND window);

// Once the webview exists, and when it goes.
void Attach(ICoreWebView2Controller* controller, ICoreWebView2* webview);
void Detach();

// A new document is loading: answers meant for the old one are dropped.
void DocumentChanged();

// A message of the top-level document, whose origin is the build's.
void Receive(const std::wstring& text);

// scheme://host[:port], lowercased, the default port left out; "" when `url` has none.
std::wstring OriginOf(const std::wstring& url);
bool IsBuildOrigin(const std::wstring& url);

// The kPostedTask message.
void RunPosted(LPARAM task);

}  // namespace mirror::channel
