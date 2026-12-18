/* CCRandomGenerateBytes for OS X 10.9, which lacks it (it arrived in 10.10). Rust's standard library calls it for
 * every random seed (hash maps, for one). This reads the kernel's random device, the same source CommonCrypto draws
 * on. build/build.sh compiles this file into the legacy-support library built for a floor below 10.10 only; the
 * library for 10.10 and later leaves the system's own function in place. */
#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <stdint.h>
#include <unistd.h>

int32_t CCRandomGenerateBytes(void *bytes, size_t count) {
  unsigned char *p = bytes;
  int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
  if (fd < 0) return -4307; /* kCCRNGFailure */
  while (count > 0) {
    ssize_t n = read(fd, p, count);
    if (n < 0 && errno == EINTR) continue;
    if (n <= 0) { close(fd); return -4307; }
    p += n;
    count -= (size_t)n;
  }
  close(fd);
  return 0; /* kCCSuccess */
}
