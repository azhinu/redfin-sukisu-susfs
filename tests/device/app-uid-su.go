// Device-only UID control; this does not reproduce an Android app's SELinux or seccomp context.
package main

import (
	"fmt"
	"os"
	"os/exec"
	"strconv"
	"syscall"
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "Usage: test-app-uid-su UID")
		os.Exit(2)
	}
	uid, err := strconv.Atoi(os.Args[1])
	if err != nil || uid < 10000 || uid > 99999 {
		fmt.Fprintln(os.Stderr, "Invalid app UID.")
		os.Exit(2)
	}
	if err := syscall.Setgroups([]int{}); err != nil {
		fmt.Fprintln(os.Stderr, "Setgroups failed:", err)
		os.Exit(2)
	}
	if err := syscall.Setresgid(uid, uid, uid); err != nil {
		fmt.Fprintln(os.Stderr, "Setresgid failed:", err)
		os.Exit(2)
	}
	if err := syscall.Setresuid(uid, uid, uid); err != nil {
		fmt.Fprintln(os.Stderr, "Setresuid failed:", err)
		os.Exit(2)
	}
	fmt.Printf("uid=%d\n", os.Getuid())
	_, statErr := os.Stat("/system/bin/su")
	fmt.Printf("su_stat_ok=%t\n", statErr == nil)
	fmt.Printf("su_access_ok=%t\n", syscall.Access("/system/bin/su", 1) == nil)
	output, err := exec.Command("/system/bin/su", "-c", "id").CombinedOutput()
	fmt.Print(string(output))
	if err != nil {
		fmt.Fprintln(os.Stderr, "Su failed:", err)
		os.Exit(1)
	}
}
