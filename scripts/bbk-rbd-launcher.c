// BBK A2 bring-up helper: launchd spawns this tiny launcher instead of
// /usr/libexec/runningboardd, because xpcproxy silently declines to exec that
// binary on this image.  The launcher immediately replaces itself with the
// real daemon, so the daemon still owns its MachServices and bootstrap check-in.
#include <unistd.h>

int
main(void)
{
	execl("/usr/libexec/runningboardd", "runningboardd", (char *)0);
	return 127;
}
