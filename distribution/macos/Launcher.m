#import <AppKit/AppKit.h>

static NSString *const AppName = @"Juu Studio Canvas";
static NSString *const CanvasURL = @"http://127.0.0.1:18766/";

@interface CanvasLauncher : NSObject <NSApplicationDelegate>
@property(nonatomic, strong) NSTask *server;
@property(nonatomic) BOOL started;
@property(nonatomic) BOOL quitting;
@end

@implementation CanvasLauncher

- (void)showFailure:(NSString *)message {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @"画布启动失败";
    alert.informativeText = message;
    [alert addButtonWithTitle:@"关闭"];
    [NSApp activateIgnoringOtherApps:YES];
    [alert runModal];
    [NSApp terminate:nil];
}

- (void)openCanvas:(id)sender {
    if (self.server.running) {
        [[NSWorkspace sharedWorkspace] openURL:[NSURL URLWithString:CanvasURL]];
        return;
    }
    self.started = YES;
    NSFileManager *files = [NSFileManager defaultManager];
    NSURL *support = [[files URLsForDirectory:NSApplicationSupportDirectory
                                     inDomains:NSUserDomainMask].firstObject URLByAppendingPathComponent:AppName];
    NSError *error = nil;
    if (![files createDirectoryAtURL:support withIntermediateDirectories:YES
                          attributes:@{NSFilePosixPermissions: @0700} error:&error]) {
        [self showFailure:error.localizedDescription];
        return;
    }
    NSURL *resources = NSBundle.mainBundle.resourceURL;
#if defined(__arm64__)
    NSString *runtime = @"runtime-arm64/bin/python3";
#else
    NSString *runtime = @"runtime-x86_64/bin/python3";
#endif
    NSURL *canvas = [resources URLByAppendingPathComponent:@"canvas"];
    NSURL *logURL = [support URLByAppendingPathComponent:@"启动日志.txt"];
    if (![files createFileAtPath:logURL.path contents:nil attributes:@{NSFilePosixPermissions: @0600}]) {
        [self showFailure:@"无法创建画布日志，请检查磁盘空间和目录权限。"];
        return;
    }
    NSFileHandle *log = [NSFileHandle fileHandleForWritingToURL:logURL error:&error];
    if (!log) {
        [self showFailure:error.localizedDescription];
        return;
    }
    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [resources URLByAppendingPathComponent:runtime];
    task.arguments = @[@"-E", @"-s", @"-B", @"-u", [canvas URLByAppendingPathComponent:@"canvas_update.py"].path,
                       @"--open", @"--blank", @"--port", @"18766", @"--data-dir",
                       [support URLByAppendingPathComponent:@"工程数据"].path];
    task.currentDirectoryURL = support;
    NSMutableDictionary *environment = [NSProcessInfo.processInfo.environment mutableCopy];
    NSString *userBin = [NSHomeDirectory() stringByAppendingPathComponent:@".local/bin"];
    environment[@"PATH"] = [@[environment[@"PATH"] ?: @"/usr/bin:/bin", userBin,
                             @"/opt/homebrew/bin", @"/usr/local/bin"] componentsJoinedByString:@":"];
    environment[@"BROWSER"] = @"/usr/bin/open";
    task.environment = environment;
    task.standardOutput = log;
    task.standardError = log;
    __weak CanvasLauncher *launcher = self;
    task.terminationHandler = ^(NSTask *finished) {
        dispatch_async(dispatch_get_main_queue(), ^{
            CanvasLauncher *owner = launcher;
            if (!owner || owner.quitting || finished != owner.server) return;
            owner.server = nil;
            if (finished.terminationStatus == 0) {
                [NSApp terminate:nil];
            } else {
                [owner showFailure:[NSString stringWithFormat:@"请查看启动日志：\n%@", logURL.path]];
            }
        });
    };
    self.server = task;
    if (![task launchAndReturnError:&error]) {
        self.server = nil;
        [self showFailure:error.localizedDescription];
    }
    [log closeFile];
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    NSMenu *menu = [[NSMenu alloc] init];
    NSMenuItem *appItem = [menu addItemWithTitle:AppName action:nil keyEquivalent:@""];
    NSMenu *appMenu = [[NSMenu alloc] initWithTitle:AppName];
    NSMenuItem *show = [appMenu addItemWithTitle:@"打开画布" action:@selector(openCanvas:) keyEquivalent:@"o"];
    show.target = self;
    [appMenu addItemWithTitle:@"退出画布" action:@selector(terminate:) keyEquivalent:@"q"];
    appItem.submenu = appMenu;
    NSApp.mainMenu = menu;
    if (!self.started) [self openCanvas:nil];
}

- (void)application:(NSApplication *)application openURLs:(NSArray<NSURL *> *)urls {
    for (NSURL *url in urls) {
        if ([url.absoluteString isEqualToString:@"juustudio-canvas://open"]) {
            [self openCanvas:nil];
            break;
        }
    }
}

- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)visible {
    if (self.started) [self openCanvas:nil];
    return NO;
}

- (void)applicationWillTerminate:(NSNotification *)notification {
    self.quitting = YES;
    if (self.server.running) [self.server terminate];
}

@end

int main(void) {
    @autoreleasepool {
        NSApplication *application = NSApplication.sharedApplication;
        __attribute__((objc_precise_lifetime)) CanvasLauncher *launcher = [[CanvasLauncher alloc] init];
        application.delegate = launcher;
        [application run];
    }
    return 0;
}
