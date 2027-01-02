/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Pyrsos.app on macOS (decision 0184): the flame in the Dock, its menu, and the programs in
   Python that do the work, `python3 -m pyrsos.start_menu WHAT`, each a process of its own.

   macOS sees this program: what it allows, such as hearing a sound card, it allows to Pyrsos.
   The station runs as long as the flame is there. Quit asks it to end as Ctrl-C would and
   waits until PTT is released and the port is closed. Each program has a pipe from this one
   at its standard input, so that it also ends when this one is killed.

   Cocoa is called through its C interface, found at run time: the compiler that builds this
   on any computer has no headers for it. Everything but waiting for a program happens on the
   main thread. */

#include <dlfcn.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

typedef void *id;
typedef void *SEL;
typedef signed char BOOL;

static id (*class_named)(const char *);
static SEL (*selector)(const char *);
static void *message; /* objc_msgSend, which has to be called with the types of each method */

static id tell(id to, const char *what) { return ((id(*)(id, SEL))message)(to, selector(what)); }
static id tell_with(id to, const char *what, id with) {
  return ((id(*)(id, SEL, id))message)(to, selector(what), with);
}
static id text(const char *utf8) {
  return ((id(*)(id, SEL, const char *))message)(class_named("NSString"),
                                                 selector("stringWithUTF8String:"), utf8);
}
static const char *utf8(id string) {
  return ((const char *(*)(id, SEL))message)(string, selector("UTF8String"));
}
static id bundle(void) { return tell(class_named("NSBundle"), "mainBundle"); }

/* In the language of the system: the texts are in en.lproj, el.lproj and es.lproj. */
static id t(const char *english) {
  return ((id(*)(id, SEL, id, id, id))message)(
      bundle(), selector("localizedStringForKey:value:table:"), text(english), NULL, NULL);
}

/* ------------------------------------------------------------------ the programs */

enum { MOST = 16, STOPS_WITHIN_S = 20 };

typedef struct {
  const char *what; /* NULL: this place is free */
  pid_t pid;
  int pipe;
  volatile int ended; /* set by the thread that waits for it, before the main thread hears */
  int lasts;          /* the app is there as long as one of these runs */
} Program;

static Program programs[MOST];
static char python[PATH_MAX];
static id app, delegate;
static int quitting;  /* macOS waits for the answer to Quit */
static int asleep;    /* the station was ended for a sleep, and starts again after it */
extern char **environ;

static void *wait_for(void *given) {
  Program *program = given;
  int status;
  while (waitpid(program->pid, &status, 0) < 0)
    ;
  program->ended = 1;
  id pool = tell(tell(class_named("NSAutoreleasePool"), "alloc"), "init");
  ((void (*)(id, SEL, SEL, id, BOOL))message)(
      delegate, selector("performSelectorOnMainThread:withObject:waitUntilDone:"),
      selector("programEnded:"), NULL, 0);
  tell(pool, "drain");
  return NULL;
}

static void start(const char *what, int lasts) {
  Program *program = NULL;
  int ends[2];
  for (int i = 0; i < MOST && !program; i++)
    if (!programs[i].what) program = &programs[i];
  if (!program || pipe(ends)) return;
  fcntl(ends[0], F_SETFD, FD_CLOEXEC);
  fcntl(ends[1], F_SETFD, FD_CLOEXEC);
  posix_spawn_file_actions_t actions;
  posix_spawn_file_actions_init(&actions);
  posix_spawn_file_actions_adddup2(&actions, ends[0], 0);
  char *arguments[] = {python, "-I", "-B", "-m", "pyrsos.start_menu", (char *)what, NULL};
  int failed = posix_spawn(&program->pid, python, &actions, NULL, arguments, environ);
  posix_spawn_file_actions_destroy(&actions);
  close(ends[0]);
  if (failed) {
    close(ends[1]);
    fprintf(stderr, "Pyrsos: cannot start %s: %s\n", python, strerror(failed));
    return;
  }
  program->what = what;
  program->pipe = ends[1];
  program->ended = 0;
  program->lasts = lasts;
  pthread_t thread;
  if (pthread_create(&thread, NULL, wait_for, program) == 0) pthread_detach(thread);
}

static int running(const char *what) { /* NULL: any that the app is there for */
  for (int i = 0; i < MOST; i++)
    if (programs[i].what && !programs[i].ended &&
        (what ? !strcmp(programs[i].what, what) : programs[i].lasts))
      return 1;
  return 0;
}

static void end(const char *what) { /* NULL: all of them */
  for (int i = 0; i < MOST; i++)
    if (programs[i].what && !programs[i].ended && (!what || !strcmp(programs[i].what, what)))
      kill(programs[i].pid, SIGINT);
}

static void program_ended(id self, SEL command, id nothing) {
  (void)self, (void)command, (void)nothing;
  for (int i = 0; i < MOST; i++)
    if (programs[i].what && programs[i].ended) {
      close(programs[i].pipe);
      programs[i].what = NULL;
    }
  if (running(NULL) || (asleep && !quitting)) return;
  if (quitting)
    ((void (*)(id, SEL, BOOL))message)(app, selector("replyToApplicationShouldTerminate:"), 1);
  else /* it was ended on its page, or could not start and has said why */
    tell_with(app, "terminate:", NULL);
}

/* ------------------------------------------------------------- what macOS tells it */

/* A station that runs already has its page opened, and no second one starts. */
static void open_page(id self, SEL command, id sender) {
  (void)self, (void)command, (void)sender;
  start("station", 1);
}
static void demo(id self, SEL command, id sender) {
  (void)self, (void)command, (void)sender;
  start("demo", 1);
}
static void report(id self, SEL command, id sender) {
  (void)self, (void)command, (void)sender;
  start("report", 0);
}
static void show_log(id self, SEL command, id sender) {
  (void)self, (void)command, (void)sender;
  start("log", 0);
}

static void did_start(id self, SEL command, id notification) {
  open_page(self, command, notification);
}

static BOOL clicked_again(id self, SEL command, id application, BOOL windows) {
  (void)application, (void)windows;
  open_page(self, command, NULL);
  return 0;
}

/* Quit, and the end of the session: NSTerminateNow is 1, NSTerminateLater 2. */
static unsigned long should_end(id self, SEL command, id application) {
  (void)self, (void)command, (void)application;
  if (!running(NULL)) return 1;
  quitting = 1;
  end(NULL);
  return 2;
}

/* Before the Mac sleeps, by its lid or its menu: USB may lose its power then, and a radio
   keyed by CAT would go on transmitting. macOS waits up to 30 s for this to return. */
static void will_sleep(id self, SEL command, id notification) {
  (void)self, (void)command, (void)notification;
  if (!running("station") && !running("again")) return;
  asleep = 1;
  end("station");
  end("again");
  for (int i = 0; i < STOPS_WITHIN_S * 20 && (running("station") || running("again")); i++)
    usleep(50000);
}

static void did_wake(id self, SEL command, id notification) {
  (void)self, (void)command, (void)notification;
  if (!asleep) return;
  asleep = 0;
  if (!quitting) start("again", 1);
}

/* ------------------------------------------------------------------------ the menu */

static void add(id menu, const char *english, const char *action, const char *key, id target) {
  id item = ((id(*)(id, SEL, id, SEL, id))message)(
      tell(class_named("NSMenuItem"), "alloc"), selector("initWithTitle:action:keyEquivalent:"),
      t(english), selector(action), text(key));
  tell_with(item, "setTarget:", target);
  tell_with(menu, "addItem:", item);
}

static void add_line(id menu) {
  tell_with(menu, "addItem:", tell(class_named("NSMenuItem"), "separatorItem"));
}

/* The Dock adds Quit itself. */
static id new_menu(int with_quit) {
  id menu = tell_with(tell(class_named("NSMenu"), "alloc"), "initWithTitle:", text("Pyrsos"));
  add(menu, "Open the page", "openPage:", "", delegate);
  add(menu, "Report after a test", "report:", "", delegate);
  add(menu, "Show the log", "showLog:", "", delegate);
  add_line(menu);
  add(menu, "Demo, without a radio", "demo:", "", delegate);
  if (with_quit) {
    add_line(menu);
    add(menu, "Quit Pyrsos", "terminate:", "q", app);
  }
  return menu;
}

static id dock_menu(id self, SEL command, id application) {
  (void)self, (void)command, (void)application;
  static id menu;
  if (!menu) menu = new_menu(0);
  return menu;
}

static id new_delegate(void) {
  id (*new_class)(id, const char *, size_t) = dlsym(RTLD_DEFAULT, "objc_allocateClassPair");
  BOOL (*add_method)(id, SEL, void *, const char *) = dlsym(RTLD_DEFAULT, "class_addMethod");
  void (*register_class)(id) = dlsym(RTLD_DEFAULT, "objc_registerClassPair");
  id kind = new_class(class_named("NSObject"), "PyrsosDelegate", 0);
  struct {
    const char *name;
    void *function;
    const char *types;
  } methods[] = {
      {"applicationDidFinishLaunching:", did_start, "v@:@"},
      {"applicationShouldHandleReopen:hasVisibleWindows:", clicked_again, "c@:@c"},
      {"applicationShouldTerminate:", should_end, "Q@:@"},
      {"applicationDockMenu:", dock_menu, "@@:@"},
      {"programEnded:", program_ended, "v@:@"},
      {"willSleep:", will_sleep, "v@:@"},
      {"didWake:", did_wake, "v@:@"},
      {"openPage:", open_page, "v@:@"},
      {"report:", report, "v@:@"},
      {"showLog:", show_log, "v@:@"},
      {"demo:", demo, "v@:@"},
  };
  for (size_t i = 0; i < sizeof methods / sizeof *methods; i++)
    add_method(kind, selector(methods[i].name), methods[i].function, methods[i].types);
  register_class(kind);
  return tell(tell(kind, "alloc"), "init");
}

static void hear(id center, const char *method, const char *name) {
  ((void (*)(id, SEL, id, SEL, id, id))message)(center,
                                                selector("addObserver:selector:name:object:"),
                                                delegate, selector(method), text(name), NULL);
}

int main(void) {
  if (!dlopen("/usr/lib/libobjc.A.dylib", RTLD_NOW | RTLD_GLOBAL) ||
      !dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", RTLD_NOW | RTLD_GLOBAL)) {
    fprintf(stderr, "Pyrsos: %s\n", dlerror());
    return 1;
  }
  class_named = dlsym(RTLD_DEFAULT, "objc_getClass");
  selector = dlsym(RTLD_DEFAULT, "sel_registerName");
  message = dlsym(RTLD_DEFAULT, "objc_msgSend");
  tell(tell(class_named("NSAutoreleasePool"), "alloc"), "init");
  app = tell(class_named("NSApplication"), "sharedApplication");
  snprintf(python, sizeof python, "%s/python/bin/python3", utf8(tell(bundle(), "resourcePath")));
  setenv("PYRSOS_LANGUAGE",
         utf8(tell(tell(bundle(), "preferredLocalizations"), "firstObject")), 1);

  /* While it runs, the Mac does not fall asleep by itself and does not slow it down in the
     background: NSActivityUserInitiated, which holds both, and NSActivityLatencyCritical. */
  id activity = ((id(*)(id, SEL, unsigned long long, id))message)(
      tell(class_named("NSProcessInfo"), "processInfo"),
      selector("beginActivityWithOptions:reason:"), 0x00FFFFFFULL | 0xFF00000000ULL,
      text("A radio station is running"));
  tell(activity, "retain");

  delegate = new_delegate();
  tell_with(app, "setDelegate:", delegate);
  id bar = tell(tell(class_named("NSMenu"), "alloc"), "init");
  id item = tell(tell(class_named("NSMenuItem"), "alloc"), "init");
  tell_with(bar, "addItem:", item);
  tell_with(item, "setSubmenu:", new_menu(1));
  tell_with(app, "setMainMenu:", bar);
  id center = tell(tell(class_named("NSWorkspace"), "sharedWorkspace"), "notificationCenter");
  hear(center, "willSleep:", "NSWorkspaceWillSleepNotification");
  hear(center, "didWake:", "NSWorkspaceDidWakeNotification");
  tell(app, "run");
  return 0;
}
