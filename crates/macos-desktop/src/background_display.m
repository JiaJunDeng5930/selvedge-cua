#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#import <ColorSync/ColorSync.h>
#import <ScreenCaptureKit/ScreenCaptureKit.h>
#import <dlfcn.h>
#import <fcntl.h>
#import <math.h>
#import <sys/file.h>
#import <unistd.h>

@protocol VirtualDisplayDescriptor
@property(nonatomic) unsigned int vendorID, productID, serialNumber, serialNum, maxPixelsWide, maxPixelsHigh;
@property(nonatomic) CGSize sizeInMillimeters;
@property(nonatomic) CGPoint whitePoint, redPrimary, greenPrimary, bluePrimary;
@property(strong, nonatomic) dispatch_queue_t queue;
@property(copy, nonatomic) NSString *name;
@end

@protocol VirtualDisplay
- (instancetype)initWithDescriptor:(id)descriptor;
- (BOOL)applySettings:(id)settings;
@property(readonly) CGDirectDisplayID displayID;
@end

@protocol VirtualDisplaySettings
@property(nonatomic) unsigned int hiDPI;
@property(copy, nonatomic) NSArray *modes;
@end

@protocol VirtualDisplayMode
- (instancetype)initWithWidth:(unsigned int)width height:(unsigned int)height refreshRate:(double)rate;
@end

static id<VirtualDisplay> backgroundDisplay;
static NSStatusItem *returnItem;
static id activationObserver;
static int displayLock = -1;
static void (*backgroundEvent)(int32_t);
enum { maxDisplays = 32 };

@interface BackgroundWindowMenu : NSObject
- (void)returnWindows:(id)sender;
@end

@implementation BackgroundWindowMenu
- (void)returnWindows:(id)sender {
    (void)sender;
    if (backgroundEvent) backgroundEvent(0);
}
@end

static BackgroundWindowMenu *menuTarget;

static void onMain(dispatch_block_t block) {
    if (NSThread.isMainThread) block();
    else dispatch_sync(dispatch_get_main_queue(), block);
}

static unsigned displays(CGDirectDisplayID *ids) {
    uint32_t count = 0;
    if (CGGetActiveDisplayList(0, NULL, &count) || count == 0 || count > maxDisplays) return 0;
    if (CGGetActiveDisplayList(maxDisplays, ids, &count)) return 0;
    return count;
}

static CGRect windowBounds(NSDictionary *window) {
    CGRect frame = CGRectNull;
    id value = window[(id)kCGWindowBounds];
    if (value) CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)value, &frame);
    return frame;
}

int32_t selvedge_background_foreground(void) {
    @autoreleasepool {
        return NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier;
    }
}

// Bounds and stacking are sufficient to recognize many fully covered windows.
// Inset the solid portion of covering windows to avoid treating corners,
// shadows, and borders as cover. Unknown bounds or opacity protect the app.
static void appendNonempty(NSMutableArray<NSValue *> *pieces, CGRect rect) {
    if (!CGRectIsEmpty(rect)) [pieces addObject:[NSValue valueWithRect:rect]];
}

static BOOL opaqueWindow(NSNumber *window, NSMutableDictionary *verified) {
    if (!window) return NO;
    NSNumber *cached = verified[window];
    if (cached) return cached.boolValue;
    int (*connection)(void) = dlsym(RTLD_DEFAULT, "CGSMainConnectionID");
    CGError (*opacity)(int, uint32_t, bool *) = dlsym(RTLD_DEFAULT, "CGSGetWindowOpacity");
    bool opaque = false;
    BOOL known = connection && opacity && !opacity(connection(), window.unsignedIntValue, &opaque) && opaque;
    verified[window] = @(known);
    return known;
}

@interface BackgroundAlpha : NSObject
@property(nonatomic) CGRect frame;
@property(nonatomic) size_t width, height;
@property(nonatomic, strong) NSData *samples;
@end
@implementation BackgroundAlpha
@end

@interface BackgroundCoverage : NSObject
@property(nonatomic) BOOL enumerated;
@property(nonatomic, strong) SCShareableContent *content;
@property(nonatomic, strong) NSMutableDictionary<NSNumber *, id> *cache;
- (BOOL)window:(NSNumber *)window matches:(CGRect)expected opaqueIn:(CGRect)intersection;
@end

@implementation BackgroundCoverage
- (BackgroundAlpha *)sample:(NSNumber *)window {
    if (@available(macOS 14.0, *)) {
        if (!self.enumerated) {
            self.enumerated = YES;
            if (!CGPreflightScreenCaptureAccess()) return nil;
            dispatch_semaphore_t ready = dispatch_semaphore_create(0);
            __block SCShareableContent *content;
            [SCShareableContent getShareableContentExcludingDesktopWindows:NO onScreenWindowsOnly:YES
                completionHandler:^(SCShareableContent *result, NSError *error) {
                    if (!error) content = result;
                    dispatch_semaphore_signal(ready);
                }];
            if (dispatch_semaphore_wait(ready, dispatch_time(DISPATCH_TIME_NOW, 250 * NSEC_PER_MSEC))) return nil;
            self.content = content;
        }
        SCWindow *selected = nil;
        for (SCWindow *candidate in self.content.windows) {
            if (candidate.windowID == window.unsignedIntValue) { selected = candidate; break; }
        }
        if (!selected) return nil;
        SCContentFilter *filter = [[SCContentFilter alloc] initWithDesktopIndependentWindow:selected];
        double width = ceil(CGRectGetWidth(selected.frame) * filter.pointPixelScale);
        double height = ceil(CGRectGetHeight(selected.frame) * filter.pointPixelScale);
        if (width < 1 || height < 1 || width * height > 16777216) return nil;
        SCStreamConfiguration *config = [SCStreamConfiguration new];
        config.width = (size_t)width;
        config.height = (size_t)height;
        config.showsCursor = NO;
        config.ignoreShadowsSingleWindow = YES;
        config.backgroundColor = NSColor.clearColor.CGColor;
        if (@available(macOS 14.2, *)) config.includeChildWindows = NO;
        dispatch_semaphore_t ready = dispatch_semaphore_create(0);
        __block id snapshot;
        [SCScreenshotManager captureImageWithFilter:filter configuration:config
            completionHandler:^(CGImageRef image, NSError *error) {
                if (image && !error) snapshot = CFBridgingRelease(CGImageRetain(image));
                dispatch_semaphore_signal(ready);
            }];
        if (dispatch_semaphore_wait(ready, dispatch_time(DISPATCH_TIME_NOW, 250 * NSEC_PER_MSEC))
            || !snapshot) return nil;
        CGImageRef image = (__bridge CGImageRef)snapshot;
        size_t w = CGImageGetWidth(image), h = CGImageGetHeight(image);
        CGImageAlphaInfo info = CGImageGetAlphaInfo(image);
        if (!w || !h || w > 16777216 / h || info == kCGImageAlphaNone
            || info == kCGImageAlphaNoneSkipFirst || info == kCGImageAlphaNoneSkipLast) return nil;
        NSMutableData *samples = [NSMutableData dataWithLength:w * h];
        CGContextRef context = CGBitmapContextCreate(samples.mutableBytes, w, h, 8, w, NULL,
            (CGBitmapInfo)kCGImageAlphaOnly);
        if (!context) return nil;
        CGContextDrawImage(context, CGRectMake(0, 0, w, h), image);
        CGContextRelease(context);
        BackgroundAlpha *sample = [BackgroundAlpha new];
        sample.frame = selected.frame;
        sample.width = w;
        sample.height = h;
        sample.samples = samples;
        return sample;
    }
    return nil;
}

- (BOOL)window:(NSNumber *)window matches:(CGRect)expected opaqueIn:(CGRect)intersection {
    if (!self.cache) self.cache = [NSMutableDictionary dictionary];
    id stored = self.cache[window];
    if (!stored) {
        stored = [self sample:window] ?: NSNull.null;
        self.cache[window] = stored;
    }
    if (stored == NSNull.null) return NO;
    BackgroundAlpha *sample = stored;
    CGRect frame = sample.frame;
    if (fabs(expected.origin.x - frame.origin.x) > 2 || fabs(expected.origin.y - frame.origin.y) > 2
        || fabs(expected.size.width - frame.size.width) > 2 || fabs(expected.size.height - frame.size.height) > 2
        || !CGRectContainsRect(frame, intersection)) return NO;
    double sx = sample.width / frame.size.width, sy = sample.height / frame.size.height;
    size_t left = MAX(0, floor((CGRectGetMinX(intersection) - frame.origin.x) * sx));
    size_t right = MIN(sample.width, ceil((CGRectGetMaxX(intersection) - frame.origin.x) * sx));
    size_t top = MAX(0, floor((CGRectGetMinY(intersection) - frame.origin.y) * sy));
    size_t bottom = MIN(sample.height, ceil((CGRectGetMaxY(intersection) - frame.origin.y) * sy));
    const uint8_t *alpha = sample.samples.bytes;
    for (size_t y = top; y < bottom; ++y) {
        for (size_t x = left; x < right; ++x) {
            if (alpha[y * sample.width + x] != 255) return NO;
        }
    }
    return right > left && bottom > top;
}
@end

static BOOL covered(CGRect frame, NSArray<NSDictionary *> *covers, NSMutableDictionary *verified,
    BackgroundCoverage *samples) {
    NSMutableArray<NSValue *> *remaining = [NSMutableArray arrayWithObject:[NSValue valueWithRect:frame]];
    for (NSDictionary *cover in covers) {
        CGRect solid = CGRectInset(windowBounds(cover), 20, 20);
        CGRect overlap = CGRectIntersection(frame, solid);
        NSNumber *number = cover[(id)kCGWindowNumber];
        if (CGRectIsEmpty(overlap) || !opaqueWindow(number, verified)
            || (samples && ![samples window:number matches:windowBounds(cover) opaqueIn:overlap])) continue;
        if (CGRectContainsRect(solid, frame)) return YES;
        NSMutableArray<NSValue *> *next = [NSMutableArray array];
        for (NSValue *piece in remaining) {
            CGRect rect = piece.rectValue, overlap = CGRectIntersection(rect, solid);
            if (CGRectIsEmpty(overlap)) {
                [next addObject:piece];
                continue;
            }
            appendNonempty(next, CGRectMake(CGRectGetMinX(rect), CGRectGetMinY(rect),
                CGRectGetWidth(rect), CGRectGetMinY(overlap) - CGRectGetMinY(rect)));
            appendNonempty(next, CGRectMake(CGRectGetMinX(rect), CGRectGetMaxY(overlap),
                CGRectGetWidth(rect), CGRectGetMaxY(rect) - CGRectGetMaxY(overlap)));
            appendNonempty(next, CGRectMake(CGRectGetMinX(rect), CGRectGetMinY(overlap),
                CGRectGetMinX(overlap) - CGRectGetMinX(rect), CGRectGetHeight(overlap)));
            appendNonempty(next, CGRectMake(CGRectGetMaxX(overlap), CGRectGetMinY(overlap),
                CGRectGetMaxX(rect) - CGRectGetMaxX(overlap), CGRectGetHeight(overlap)));
        }
        if (next.count == 0) return YES;
        // A fractured region is protected instead of making input wait for
        // an arbitrarily complicated window arrangement.
        if (next.count > 64) return NO;
        remaining = next;
    }
    return NO;
}

// The common case is a window with some exposed area. Describe only
// windows above that target first. A complete desktop snapshot is needed
// only when the target could be covered, to check the process's siblings.
static BOOL targetCouldBeCovered(int32_t pid, uint32_t windowID, CGRect frame,
    CGDirectDisplayID *ids, unsigned count, uint32_t virtualID) {
    NSArray<NSDictionary *> *above = CFBridgingRelease(CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenAboveWindow | kCGWindowListExcludeDesktopElements, windowID));
    if (!above) return NO;
    NSMutableArray<NSDictionary *> *candidates = [NSMutableArray array];
    for (NSDictionary *window in above) {
        if ([window[(id)kCGWindowOwnerPID] intValue] != pid
            && [window[(id)kCGWindowLayer] intValue] == 0
            && [window[(id)kCGWindowAlpha] doubleValue] >= 1
            && CGRectIntersectsRect(frame, windowBounds(window))) {
            [candidates addObject:window];
        }
    }
    if (!candidates.count) return NO;
    NSMutableDictionary *verified = [NSMutableDictionary dictionary];
    for (unsigned index = 0; index < count; ++index) {
        if (ids[index] == virtualID) continue;
        CGRect part = CGRectIntersection(frame, CGDisplayBounds(ids[index]));
        if (!CGRectIsEmpty(part) && !covered(part, candidates, verified, nil)) return NO;
    }
    return YES;
}

int32_t selvedge_background_visibility(int32_t pid, uint32_t windowID, uint32_t virtualID, const double *bounds, bool confirmPixels) {
    @autoreleasepool {
        int32_t foreground = selvedge_background_foreground();
        if (foreground <= 0 || foreground == pid) return 0;
        CGDirectDisplayID ids[maxDisplays];
        unsigned count = displays(ids);
        if (!count) return 0;
        CGRect virtualBounds = virtualID ? CGDisplayBounds(virtualID) : CGRectNull;
        CGRect target = CGRectMake(bounds[0], bounds[1], bounds[2], bounds[3]);
        if (confirmPixels && !CGRectContainsRect(virtualBounds, target)
            && !targetCouldBeCovered(pid, windowID, target, ids, count, virtualID)) return 0;
        NSArray<NSDictionary *> *windows = CFBridgingRelease(CGWindowListCopyWindowInfo(
            kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, 0));
        if (!windows) return 0;
        NSMutableArray<NSDictionary *> *covers = [NSMutableArray array];
        NSMutableDictionary *verified = [NSMutableDictionary dictionary];
        NSMutableArray<NSArray *> *exposureChecks = [NSMutableArray array];
        int32_t result = 0;
        for (NSDictionary *window in windows) {
            CGRect frame = windowBounds(window);
            int32_t owner = [window[(id)kCGWindowOwnerPID] intValue];
            uint32_t wid = [window[(id)kCGWindowNumber] unsignedIntValue];
            int layer = [window[(id)kCGWindowLayer] intValue];
            NSNumber *alpha = window[(id)kCGWindowAlpha];
            if (owner == pid) {
                if (CGRectIsEmpty(frame) || !alpha) return 0;
                if (wid == windowID && layer == 0) {
                    if (!CGRectEqualToRect(frame, target)) return 0;
                    result = virtualID && CGRectContainsRect(virtualBounds, frame) ? 2 : 1;
                }
                if (alpha.doubleValue <= 0) continue;
                for (unsigned i = 0; i < count; ++i) {
                    if (ids[i] == virtualID) continue;
                    CGRect part = CGRectIntersection(frame, CGDisplayBounds(ids[i]));
                    if (CGRectIsEmpty(part)) continue;
                    if (!covered(part, covers, verified, nil)) return 0;
                    if (confirmPixels) [exposureChecks addObject:@[[NSValue valueWithRect:part], [covers copy]]];
                }
            } else if (layer == 0 && alpha.doubleValue >= 1 && !CGRectIsEmpty(frame)) {
                [covers addObject:window];
            }
        }
        if (result == 1) {
            // Reading Dock preferences only helps when a placement is
            // possible. Ordinary visible-window input never needs it.
            NSRunningApplication *app = [NSRunningApplication runningApplicationWithProcessIdentifier:pid];
            NSDictionary *spaces = [NSUserDefaults.standardUserDefaults persistentDomainForName:@"com.apple.spaces"];
            NSDictionary *bindings = spaces[@"app-bindings"];
            if (app.bundleIdentifier && [bindings isKindOfClass:NSDictionary.class]
                && bindings[app.bundleIdentifier]) return 0;
        }
        if (result == 1 && exposureChecks.count) {
            BackgroundCoverage *samples = [BackgroundCoverage new];
            for (NSArray *entry in exposureChecks) {
                if (!covered([entry[0] rectValue], entry[1], verified, samples)) return 0;
            }
        }
        return result;
    }
}

static void closeDisplay(void) {
    if (activationObserver) {
        [NSWorkspace.sharedWorkspace.notificationCenter removeObserver:activationObserver];
        activationObserver = nil;
    }
    if (returnItem) {
        [NSStatusBar.systemStatusBar removeStatusItem:returnItem];
        returnItem = nil;
        menuTarget = nil;
    }
    backgroundEvent = NULL;
    backgroundDisplay = nil;
    if (displayLock != -1) {
        close(displayLock);
        displayLock = -1;
    }
}

static CGRect openDisplay(void (*callback)(int32_t)) {
    CGDirectDisplayID ids[maxDisplays];
    CGRect oldBounds[maxDisplays];
    unsigned count = displays(ids);
    if (!count || !dlsym(RTLD_DEFAULT, "CGSProcessAssignToSpace")
        || !dlsym(RTLD_DEFAULT, "CGSManagedDisplayGetCurrentSpace")
        || !dlsym(RTLD_DEFAULT, "CGSCopySpacesForWindows")
        || !dlsym(RTLD_DEFAULT, "_AXUIElementGetWindow")) return CGRectZero;

    NSString *lockPath = [NSTemporaryDirectory() stringByAppendingPathComponent:@"selvedge-background-display.lock"];
    displayLock = open(lockPath.fileSystemRepresentation, O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_RDWR, 0600);
    if (displayLock < 0 || flock(displayLock, LOCK_EX | LOCK_NB)) {
        closeDisplay();
        return CGRectZero;
    }

    CGDirectDisplayID main = CGMainDisplayID();
    CGRect edge = CGDisplayBounds(main);
    unsigned width = 0, height = 0;
    for (unsigned i = 0; i < count; ++i) {
        CGRect frame = CGDisplayBounds(ids[i]);
        oldBounds[i] = frame;
        width = MAX(width, (unsigned)ceil(frame.size.width));
        height = MAX(height, (unsigned)ceil(frame.size.height));
        if (CGRectGetMaxX(frame) > CGRectGetMaxX(edge)) edge = frame;
    }
    id<VirtualDisplayDescriptor> descriptor = [NSClassFromString(@"CGVirtualDisplayDescriptor") new];
    descriptor.name = @"Selvedge Background";
    descriptor.vendorID = 525;
    descriptor.productID = 744;
    if ([(id)descriptor respondsToSelector:@selector(setSerialNumber:)]) descriptor.serialNumber = 125465;
    if ([(id)descriptor respondsToSelector:@selector(setSerialNum:)]) descriptor.serialNum = 125465;
    descriptor.maxPixelsWide = width;
    descriptor.maxPixelsHigh = height;
    descriptor.sizeInMillimeters = CGSizeMake(width * .24, height * .24);
    descriptor.whitePoint = CGPointMake(.3127, .3290);
    descriptor.redPrimary = CGPointMake(.64, .33);
    descriptor.greenPrimary = CGPointMake(.30, .60);
    descriptor.bluePrimary = CGPointMake(.15, .06);
    descriptor.queue = dispatch_get_main_queue();
    backgroundDisplay = [(id<VirtualDisplay>)[NSClassFromString(@"CGVirtualDisplay") alloc]
        initWithDescriptor:descriptor];
    id<VirtualDisplaySettings> settings = [NSClassFromString(@"CGVirtualDisplaySettings") new];
    id<VirtualDisplayMode> mode = [(id<VirtualDisplayMode>)[NSClassFromString(@"CGVirtualDisplayMode") alloc]
        initWithWidth:width height:height refreshRate:30];
    if (!backgroundDisplay || !settings || !mode) {
        closeDisplay();
        return CGRectZero;
    }
    settings.hiDPI = 0;
    settings.modes = @[mode];
    if (![backgroundDisplay applySettings:settings]) {
        closeDisplay();
        return CGRectZero;
    }

    CGDirectDisplayID displayID = backgroundDisplay.displayID;
    CGDisplayConfigRef config;
    CGError result = CGBeginDisplayConfiguration(&config);
    if (!result) {
        result = CGConfigureDisplayOrigin(config, displayID, (int32_t)CGRectGetMaxX(edge),
            (int32_t)CGRectGetMaxY(edge));
        // The default placement of a newly attached display can alter the
        // other origins. Put every original display back in this transaction.
        for (unsigned i = 0; !result && i < count; ++i) {
            result = CGConfigureDisplayOrigin(config, ids[i], (int32_t)oldBounds[i].origin.x,
                (int32_t)oldBounds[i].origin.y);
        }
        if (result) CGCancelDisplayConfiguration(config);
        else result = CGCompleteDisplayConfiguration(config, kCGConfigureForSession);
    }
    CGRect bounds = CGDisplayBounds(displayID);
    BOOL stable = !result && main == CGMainDisplayID() && !CGDisplayIsInMirrorSet(displayID);
    for (unsigned i = 0; i < count; ++i) {
        stable &= CGRectEqualToRect(oldBounds[i], CGDisplayBounds(ids[i]));
        stable &= !CGRectIntersectsRect(oldBounds[i], bounds);
    }
    if (!stable || CGRectIsEmpty(bounds)) {
        closeDisplay();
        return CGRectZero;
    }
    backgroundEvent = callback;
    activationObserver = [NSWorkspace.sharedWorkspace.notificationCenter
        addObserverForName:NSWorkspaceDidActivateApplicationNotification object:nil
        queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *notification) {
            NSRunningApplication *app = notification.userInfo[NSWorkspaceApplicationKey];
            if (backgroundEvent && app.processIdentifier > 0) backgroundEvent(app.processIdentifier);
        }];
    return bounds;
}

uint32_t selvedge_background_open(double *bounds, void (*callback)(int32_t)) {
    __block uint32_t displayID = 0;
    onMain(^{
        @autoreleasepool {
            CGRect frame = backgroundDisplay ? CGDisplayBounds(backgroundDisplay.displayID) : openDisplay(callback);
            if (CGRectIsEmpty(frame)) return;
            bounds[0] = frame.origin.x;
            bounds[1] = frame.origin.y;
            bounds[2] = frame.size.width;
            bounds[3] = frame.size.height;
            displayID = backgroundDisplay.displayID;
        }
    });
    return displayID;
}

void selvedge_background_close(void) {
    onMain(^{ @autoreleasepool { closeDisplay(); } });
}

void selvedge_background_show_return(void) {
    onMain(^{
        if (returnItem || !backgroundDisplay) return;
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        menuTarget = [BackgroundWindowMenu new];
        returnItem = [NSStatusBar.systemStatusBar statusItemWithLength:NSVariableStatusItemLength];
        returnItem.button.title = @"Selvedge";
        NSMenu *menu = [[NSMenu alloc] initWithTitle:@"Selvedge"];
        NSMenuItem *item = [menu addItemWithTitle:@"Take Back Background Windows"
            action:@selector(returnWindows:) keyEquivalent:@""];
        item.target = menuTarget;
        returnItem.menu = menu;
    });
}

static uint64_t displaySpace(uint32_t display) {
    int (*connection)(void) = dlsym(RTLD_DEFAULT, "CGSMainConnectionID");
    uint64_t (*currentSpace)(int, CFStringRef) = dlsym(RTLD_DEFAULT, "CGSManagedDisplayGetCurrentSpace");
    if (!display || !connection || !currentSpace) return 0;
    CFUUIDRef uuid = CGDisplayCreateUUIDFromDisplayID(display);
    if (!uuid) return 0;
    CFStringRef name = CFUUIDCreateString(NULL, uuid);
    uint64_t space = currentSpace(connection(), name);
    CFRelease(name);
    CFRelease(uuid);
    return space;
}

uint64_t selvedge_background_space(uint32_t display) {
    uint64_t space = displaySpace(display);
    CGDirectDisplayID ids[maxDisplays];
    unsigned count = displays(ids);
    if (!space || !count) return 0;
    for (unsigned index = 0; index < count; ++index) {
        if (ids[index] == display) continue;
        uint64_t userSpace = displaySpace(ids[index]);
        if (!userSpace || userSpace == space) return 0;
    }
    return space;
}

bool selvedge_background_assign(int32_t pid, uint64_t space) {
    int (*connection)(void) = dlsym(RTLD_DEFAULT, "CGSMainConnectionID");
    void (*assign)(int, int32_t, uint64_t) = dlsym(RTLD_DEFAULT, "CGSProcessAssignToSpace");
    if (!connection || !assign || pid <= 0) return false;
    assign(connection(), pid, space);
    return true;
}

bool selvedge_background_in_space(uint32_t windowID, uint64_t space) {
    @autoreleasepool {
        int (*connection)(void) = dlsym(RTLD_DEFAULT, "CGSMainConnectionID");
        CFArrayRef (*copySpaces)(int, int, CFArrayRef) = dlsym(RTLD_DEFAULT, "CGSCopySpacesForWindows");
        if (!connection || !copySpaces || !space) return false;
        NSArray *spaces = CFBridgingRelease(copySpaces(connection(), 7, (__bridge CFArrayRef)@[@(windowID)]));
        return [spaces containsObject:@(space)];
    }
}

static bool readAXFrame(AXUIElementRef window, const double *expected) {
    CFTypeRef position = NULL, size = NULL;
    CGPoint origin;
    CGSize dimensions;
    bool read = AXUIElementCopyAttributeValue(window, kAXPositionAttribute, &position) == kAXErrorSuccess
        && AXUIElementCopyAttributeValue(window, kAXSizeAttribute, &size) == kAXErrorSuccess
        && position && size
        && CFGetTypeID(position) == AXValueGetTypeID() && CFGetTypeID(size) == AXValueGetTypeID()
        && AXValueGetValue((AXValueRef)position, kAXValueCGPointType, &origin)
        && AXValueGetValue((AXValueRef)size, kAXValueCGSizeType, &dimensions);
    if (position) CFRelease(position);
    if (size) CFRelease(size);
    return read && fabs(origin.x - expected[0]) < 1 && fabs(origin.y - expected[1]) < 1
        && fabs(dimensions.width - expected[2]) < 1 && fabs(dimensions.height - expected[3]) < 1;
}

bool selvedge_background_move(int32_t pid, uint32_t windowID, const double *expected, double x, double y, bool requireInactive) {
    @autoreleasepool {
        AXError (*lookup)(AXUIElementRef, uint32_t *) = dlsym(RTLD_DEFAULT, "_AXUIElementGetWindow");
        if (!lookup || !AXIsProcessTrusted()) return false;
        AXUIElementRef app = AXUIElementCreateApplication(pid);
        if (!app) return false;
        AXUIElementSetMessagingTimeout(app, .25f);
        CFTypeRef windows = NULL;
        AXError read = AXUIElementCopyAttributeValue(app, kAXWindowsAttribute, &windows);
        CFRelease(app);
        if (read != kAXErrorSuccess || !windows || CFGetTypeID(windows) != CFArrayGetTypeID()) {
            if (windows) CFRelease(windows);
            return false;
        }
        bool moved = false;
        for (CFIndex i = 0; i < CFArrayGetCount(windows); ++i) {
            AXUIElementRef candidate = (AXUIElementRef)CFArrayGetValueAtIndex(windows, i);
            uint32_t observed = 0;
            if (CFGetTypeID(candidate) != AXUIElementGetTypeID()
                || lookup(candidate, &observed) || observed != windowID) continue;
            if (!readAXFrame(candidate, expected)
                || (requireInactive && selvedge_background_foreground() == pid)) break;
            CGPoint origin = CGPointMake(x, y);
            AXValueRef point = AXValueCreate(kAXValueCGPointType, &origin);
            moved = point && AXUIElementSetAttributeValue(candidate, kAXPositionAttribute, point) == kAXErrorSuccess;
            if (point) CFRelease(point);
            break;
        }
        CFRelease(windows);
            return moved;
    }
}

bool selvedge_background_has_windows(uint32_t display, int32_t pid) {
    @autoreleasepool {
        CGRect frame = CGDisplayBounds(display);
        if (CGRectIsEmpty(frame)) return false;
        NSArray<NSDictionary *> *windows = CFBridgingRelease(CGWindowListCopyWindowInfo(
            kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, 0));
        if (!windows) return true;
        for (NSDictionary *window in windows) {
            if ([window[(id)kCGWindowLayer] intValue] == 0
                && (!pid || [window[(id)kCGWindowOwnerPID] intValue] == pid)
                && CGRectIntersectsRect(frame, windowBounds(window))) return true;
        }
        return false;
    }
}
