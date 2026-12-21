/* PipBridge.app: starts the Python bridge as its child and waits for it. macOS asks for Bluetooth on behalf of the
   program launchd started, so that program has to live in a bundle whose Info.plist says why it needs Bluetooth;
   the python.org interpreter has no such line and is killed. BRIDGE_DIR is set by autostart.sh. */
#include <signal.h>
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>

static volatile pid_t child;
static void forward(int sig) { if (child > 0) kill(child, sig); }

int main(int argc, char **argv)
{
    char *args[32] = {BRIDGE_DIR "/.venv/bin/python", "-m", "pipbridge"};
    int n = 3;
    for (int i = 1; i < argc && n < 31; i++) args[n++] = argv[i];
    if (chdir(BRIDGE_DIR)) { perror(BRIDGE_DIR); return 1; }
    sigset_t block, old;
    sigemptyset(&block), sigaddset(&block, SIGTERM), sigaddset(&block, SIGINT);
    sigprocmask(SIG_BLOCK, &block, &old); /* no signal may slip in before the child is known */
    child = fork();
    if (child < 0) { perror("fork"); return 1; }
    if (!child) {
        sigprocmask(SIG_SETMASK, &old, NULL);
        execv(args[0], args);
        perror(args[0]);
        _exit(127);
    }
    signal(SIGTERM, forward), signal(SIGINT, forward);
    sigprocmask(SIG_SETMASK, &old, NULL);
    int st = 0;
    while (waitpid(child, &st, 0) < 0) {}
    return WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st);
}
