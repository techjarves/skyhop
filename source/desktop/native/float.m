// float(handle): clicks in this window no longer bring the app to the front, as in any NSPanel made with
// NSWindowStyleMaskNonactivatingPanel. Electron's `type: 'panel'` sets that style too late for macOS to notice.
// The window also comes and goes without the fade macOS gives panels, which would play on top of Skyhop's own motion.
// Answers whether it worked.
// letGo(): gives the keyboard back to the app in front, with every window left where it is. Answers false when
// Skyhop is that app.
// dockIcon(): where Skyhop's icon is in the Dock, as [x, y, width, height] in points from the top left of the main screen.
// Answers null when it isn't there, or when Skyhop may not look (that takes the Accessibility permission).
// Built by scripts/build_native.sh into assets/float.node.
#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>

typedef struct napi_env__ *napi_env;
typedef struct napi_value__ *napi_value;
typedef struct napi_callback_info__ *napi_callback_info;
typedef napi_value (*napi_callback)(napi_env, napi_callback_info);
extern int napi_get_cb_info(napi_env, napi_callback_info, size_t *, napi_value *, napi_value *, void **);
extern int napi_get_buffer_info(napi_env, napi_value, void **, size_t *);
extern int napi_get_boolean(napi_env, bool, napi_value *);
extern int napi_create_function(napi_env, const char *, size_t, napi_callback, void *, napi_value *);
extern int napi_get_null(napi_env, napi_value *);
extern int napi_create_array(napi_env, napi_value *);
extern int napi_create_double(napi_env, double, napi_value *);
extern int napi_set_element(napi_env, napi_value, uint32_t, napi_value);
extern int napi_set_named_property(napi_env, napi_value, const char *, napi_value);

@interface NSWindow (Skyhop)
- (void)_setPreventsActivation:(BOOL)prevents;
@end

static napi_value floatWindow(napi_env env, napi_callback_info info) {
  size_t count = 1, size = 0;
  napi_value argument = NULL, answer = NULL;
  void *data = NULL;
  bool done = false;
  if (napi_get_cb_info(env, info, &count, &argument, NULL, NULL) == 0 && count == 1 &&
      napi_get_buffer_info(env, argument, &data, &size) == 0 && size == sizeof(void *)) {
    NSView *view = (__bridge NSView *)*(void **)data; // what BrowserWindow.getNativeWindowHandle() gives
    NSWindow *window = view.window;
    window.animationBehavior = NSWindowAnimationBehaviorNone;
    if ([window respondsToSelector:@selector(_setPreventsActivation:)]) {
      [window _setPreventsActivation:YES];
      done = true;
    }
  }
  napi_get_boolean(env, done, &answer);
  return answer;
}

static napi_value letGo(napi_env env, napi_callback_info info) {
  napi_value answer = NULL;
  bool behind = NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier != getpid();
  if (behind) [NSApp deactivate];
  napi_get_boolean(env, behind, &answer);
  return answer;
}

static id attribute(id element, CFStringRef name) {
  CFTypeRef value = NULL;
  return AXUIElementCopyAttributeValue((__bridge AXUIElementRef)element, name, &value) == kAXErrorSuccess ? CFBridgingRelease(value) : nil;
}

static napi_value dockIcon(napi_env env, napi_callback_info info) {
  napi_value answer = NULL;
  napi_get_null(env, &answer);
  NSRunningApplication *dock = [NSRunningApplication runningApplicationsWithBundleIdentifier:@"com.apple.dock"].firstObject;
  if (!dock || !AXIsProcessTrusted()) return answer;
  id root = CFBridgingRelease(AXUIElementCreateApplication(dock.processIdentifier));
  AXUIElementSetMessagingTimeout((__bridge AXUIElementRef)root, 0.1); // never wait long for a busy Dock
  NSString *own = NSBundle.mainBundle.bundleURL.URLByStandardizingPath.path;
  for (id list in attribute(root, kAXChildrenAttribute)) {
    for (id item in attribute(list, kAXChildrenAttribute)) {
      NSURL *url = attribute(item, kAXURLAttribute);
      if (![url isKindOfClass:NSURL.class] || ![url.URLByStandardizingPath.path isEqualToString:own]) continue;
      id position = attribute(item, kAXPositionAttribute), extent = attribute(item, kAXSizeAttribute);
      CGPoint at;
      CGSize size;
      if (!position || !extent || !AXValueGetValue((__bridge AXValueRef)position, kAXValueTypeCGPoint, &at) ||
          !AXValueGetValue((__bridge AXValueRef)extent, kAXValueTypeCGSize, &size))
        return answer;
      double box[] = {at.x, at.y, size.width, size.height};
      napi_create_array(env, &answer);
      for (uint32_t i = 0; i < 4; i++) {
        napi_value number = NULL;
        napi_create_double(env, box[i], &number);
        napi_set_element(env, answer, i, number);
      }
      return answer;
    }
  }
  return answer;
}

__attribute__((visibility("default"))) int32_t node_api_module_get_api_version_v1(void) { return 8; }

__attribute__((visibility("default"))) napi_value napi_register_module_v1(napi_env env, napi_value exports) {
  napi_value function = NULL;
  napi_create_function(env, "float", 5, floatWindow, NULL, &function);
  napi_set_named_property(env, exports, "float", function);
  napi_create_function(env, "letGo", 5, letGo, NULL, &function);
  napi_set_named_property(env, exports, "letGo", function);
  napi_create_function(env, "dockIcon", 8, dockIcon, NULL, &function);
  napi_set_named_property(env, exports, "dockIcon", function);
  return exports;
}
