/*
 * native-mirror — what the macOS and iOS shells give an extension.
 *
 * An extension is code a copy adds from extensions/macos/ or extensions/ios/. ctrl compiles it in only for a
 * store whose entry says "extensions": true, and calls the C function its manifest names under "register" once,
 * on the main thread, before the page loads:
 *
 *   void MyExtensionRegister(void) {
 *       MirrorRegisterOp(@"thing.do", ^(NSDictionary *args, MirrorReply *reply) {
 *           [reply ok:@{ @"done": @YES }];
 *       });
 *       MirrorRegisterAbility(@"thing");
 *   }
 *
 * Handlers run on the main thread. A MirrorReply and MirrorEmit may be used from any thread.
 *
 * STATUS: untested, like the two clients — written against the documented WebKit API, never compiled.
 */

#import <Foundation/Foundation.h>

/* The error codes of the channel. */
extern NSString *const MirrorErrorBadRequest;
extern NSString *const MirrorErrorUnknownOp;
extern NSString *const MirrorErrorBusy;
extern NSString *const MirrorErrorDenied;          /* the user said no */
extern NSString *const MirrorErrorUnavailable;     /* this build cannot */
extern NSString *const MirrorErrorFailed;          /* with a message saying what */
extern NSString *const MirrorErrorUpdateRequired;

/* The answer to one request. The first ok: or fail: wins; later ones are ignored. Any thread. */
@interface MirrorReply : NSObject
/* {"id", "ok": true, "data": data}; data is an NSDictionary, an NSArray, or nil for {}. */
- (void)ok:(id)data;
/* {"id", "ok": false, "error": {"code", "message"}} */
- (void)fail:(NSString *)code message:(NSString *)message;
@end

typedef void (^MirrorOpHandler)(NSDictionary *args, MirrorReply *reply);

/* Answers requests for `op` ([a-z_.]{1,48}). One handler per op; "hello" is the shell's own. */
void MirrorRegisterOp(NSString *op, MirrorOpHandler handler);

/* Adds an ability to the list "hello" answers with. */
void MirrorRegisterAbility(NSString *ability);

/* Sends {"event": event, "data": data} to the page. Any thread. */
void MirrorEmit(NSString *event, NSDictionary *data);

/* The app.json field this extension reads ("installer", ...), or nil when the build has none. */
NSDictionary *MirrorExtensionConfig(NSString *field);

/* The store this build was made for: a stores.json id, or "direct". */
NSString *MirrorStore(void);

/* YES for a `dev` build: http allowed, inspector on. NO for every release. */
BOOL MirrorDevBuild(void);
