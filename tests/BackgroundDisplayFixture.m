#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#import <fcntl.h>
#import <unistd.h>

// A second display stands in for the user's screen during acceptance. The
// test never has to cover the screen on which the actual user is working.
@protocol DisplayMode
- (instancetype)initWithWidth:(unsigned int)width height:(unsigned int)height refreshRate:(double)hz;
@end
@protocol Display
- (instancetype)initWithDescriptor:(id)descriptor;
- (BOOL)applySettings:(id)settings;
@property(readonly) CGDirectDisplayID displayID;
@end

static id<Display> testDisplay;
static NSWindow *window, *peer, *panel;
static unsigned count;

static void printJSON(NSDictionary *event) {
    NSData *bytes = [NSJSONSerialization dataWithJSONObject:event options:0 error:NULL];
    puts([[[NSString alloc] initWithData:bytes encoding:NSUTF8StringEncoding] UTF8String]);
}

static NSWindow *makeWindow(NSRect frame, NSString *title) {
    NSWindow *result = [[NSWindow alloc] initWithContentRect:frame
        styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
    result.title = title;
    result.hasShadow = NO;
    result.backgroundColor = NSColor.whiteColor;
    return result;
}

@interface FirstMouseButton : NSButton
@end

@implementation FirstMouseButton
- (BOOL)acceptsFirstMouse:(NSEvent *)event { (void)event; return YES; }
@end

@interface Fixture : NSObject
- (void)press:(id)sender;
- (void)openPanel:(id)sender;
@end

@implementation Fixture
- (void)press:(id)sender {
    (void)sender;
    ++count;
    [window orderFrontRegardless];
    printJSON(@{@"event": @"press", @"count": @(count)});
}

- (void)openPanel:(id)sender {
    (void)sender;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 220 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{
        panel = makeWindow(NSMakeRect(300, 220, 180, 120), @"Independent fixture panel");
        [panel orderFrontRegardless];
        printJSON(@{@"event": @"panel", @"id": @(panel.windowNumber)});
    });
}
@end

static void button(Fixture *target, NSString *title, SEL action, CGFloat y) {
    FirstMouseButton *button = [[FirstMouseButton alloc] initWithFrame:NSMakeRect(10,y,150,30)];
    button.title = title;
    button.target = target;
    button.action = action;
    [window.contentView addSubview:button];
}

static void runUntilInput(void) {
    fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK);
    for (;;) {
        char buffer[4];
        if (read(STDIN_FILENO, buffer, sizeof(buffer)) >= 0) return;
        [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.02]];
    }
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        setvbuf(stdout, NULL, _IOLBF, 0);
        if (argc == 2 && !strcmp(argv[1], "display")) {
            id descriptor = [NSClassFromString(@"CGVirtualDisplayDescriptor") new];
            [descriptor setValuesForKeysWithDictionary:@{
                @"name": @"Selvedge acceptance display", @"vendorID": @526,
                @"productID": @750, @"serialNumber": @125467,
                @"maxPixelsWide": @850, @"maxPixelsHigh": @620}];
            [descriptor setValue:dispatch_get_main_queue() forKey:@"queue"];
            [descriptor setValue:[NSValue valueWithSize:NSMakeSize(210,155)] forKey:@"sizeInMillimeters"];
            testDisplay = [(id<Display>)[NSClassFromString(@"CGVirtualDisplay") alloc] initWithDescriptor:descriptor];
            id settings = [NSClassFromString(@"CGVirtualDisplaySettings") new];
            id mode = [(id<DisplayMode>)[NSClassFromString(@"CGVirtualDisplayMode") alloc]
                initWithWidth:850 height:620 refreshRate:30];
            [settings setValue:@[mode] forKey:@"modes"];
            if (![testDisplay applySettings:settings]) return 1;
            CGRect main = CGDisplayBounds(CGMainDisplayID());
            CGDisplayConfigRef config;
            if (CGBeginDisplayConfiguration(&config)) return 4;
            if (CGConfigureDisplayOrigin(config, testDisplay.displayID, (int)CGRectGetMaxX(main),
                    (int)CGRectGetMaxY(main))) {
                CGCancelDisplayConfiguration(config);
                return 5;
            }
            if (CGCompleteDisplayConfiguration(config, kCGConfigureForSession)) return 6;
            [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:.25]];
            CGDirectDisplayID displayIDs[16];
            uint32_t displayCount = 0;
            if (CGGetActiveDisplayList(16, displayIDs, &displayCount)) return 7;
            NSMutableArray *displays = [NSMutableArray array];
            for (uint32_t i = 0; i < displayCount; ++i) {
                CGRect frame = CGDisplayBounds(displayIDs[i]);
                [displays addObject:@[@(frame.origin.x), @(frame.origin.y),
                    @(frame.size.width), @(frame.size.height)]];
            }
            printJSON(@{@"event": @"display", @"id": @(testDisplay.displayID), @"bounds": displays});
            runUntilInput();
            testDisplay = nil;
            return 0;
        }
        if (argc != 3) return 2;
        CGDirectDisplayID display = (uint32_t)strtoul(argv[2], NULL, 10);
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSApp finishLaunching];
        CGRect frame = CGDisplayBounds(display);
        CGRect main = CGDisplayBounds(CGMainDisplayID());
        CGFloat left = frame.origin.x, bottom = CGRectGetMaxY(main) - CGRectGetMaxY(frame);
        Fixture *target = [Fixture new];
        NSString *mode = @(argv[1]);
        NSRect desired = NSMakeRect(left + 110, bottom + 155, 216, 151);
        if ([mode isEqualToString:@"cover"] || [mode isEqualToString:@"transparent-cover"]) {
            desired = NSMakeRect(left + 45, bottom + 85, 390, 395);
            if ([mode isEqualToString:@"transparent-cover"]) {
                window = [[NSWindow alloc] initWithContentRect:desired styleMask:NSWindowStyleMaskBorderless
                    backing:NSBackingStoreBuffered defer:NO];
                window.opaque = NO;
                window.hasShadow = NO;
                window.backgroundColor = NSColor.clearColor;
                NSView *patch = [[NSView alloc] initWithFrame:NSMakeRect(0,0,40,40)];
                patch.wantsLayer = YES;
                patch.layer.backgroundColor = NSColor.whiteColor.CGColor;
                [window.contentView addSubview:patch];
            } else {
                window = makeWindow(desired, @"User workspace cover");
                window.opaque = YES;
            }
            [window orderFrontRegardless];
        } else {
            window = makeWindow(desired, @"Background display fixture");
            button(target, @"Raise original window", @selector(press:), 93);
            button(target, @"Open panel", @selector(openPanel:), 47);
            if ([mode isEqualToString:@"visible"]) [window orderFrontRegardless];
            else [window orderBack:nil];
            if ([mode isEqualToString:@"with-peer"]) {
                peer = makeWindow(NSMakeRect(left + 485, bottom + 155, 180, 180), @"Visible sibling");
                [peer orderFrontRegardless];
                [peer setFrameOrigin:NSMakePoint(left + 485, bottom + 155)];
            }
        }
        [window setFrameOrigin:desired.origin];
        [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:.2]];
        CGRect observed = CGRectNull;
        NSArray<NSDictionary *> *stats = CFBridgingRelease(CGWindowListCopyWindowInfo(
            kCGWindowListOptionIncludingWindow, (uint32_t)window.windowNumber));
        for (NSDictionary *item in stats) {
            if ([item[(id)kCGWindowNumber] unsignedIntValue] != window.windowNumber) continue;
            CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)item[(id)kCGWindowBounds], &observed);
            break;
        }
        if (NSApp.isActive) [NSApp deactivate];
        printJSON(@{@"event": @"ready", @"id": @(window.windowNumber),
            @"peer": @(peer.windowNumber), @"pid": @(getpid()),
            @"actual": @[@(observed.origin.x), @(observed.origin.y), @(observed.size.width), @(observed.size.height)],
            @"display": @[@(frame.origin.x), @(frame.origin.y), @(frame.size.width), @(frame.size.height)],
            @"inside": @(CGRectContainsRect(frame, observed))});
        fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK);
        [NSTimer scheduledTimerWithTimeInterval:.02 repeats:YES block:^(NSTimer *timer) {
            (void)timer;
            if (NSApp.isActive) [NSApp deactivate];
            char buffer[4];
            if (read(STDIN_FILENO, buffer, sizeof(buffer)) >= 0) exit(0);
        }];
        [NSApp run];
        (void)[target self];
        return 0;
    }
}
