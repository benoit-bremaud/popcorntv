//go:build linux

package main

import (
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"golang.org/x/sys/unix"
)

const packet = `{"device":"7","inode":"8","issuedAtMs":1000,"mountId":17,"mountNamespace":"mnt:[456]","networkNamespace":"net:[123]","projectId":42,"uid":1000,"validUntilMs":6000,"version":1}`
const mounts = "1 2 0:99 / / ro,relatime - overlay overlay rw\n17 1 0:7 /retrieval/transfer/downloads /data ro,nosuid,nodev,noexec,relatime - ext4 /dev/loop7 rw\n"

type fakeKernel struct {
	calls            []string
	failure          string
	before, after    observation
	count            int
	clock, readDelay int64
}

func fixture() *fakeKernel {
	value := observation{device: 7, inode: 8, uid: 1000, mode: 0040700, project: 42, xflags: 0x200,
		fdMount: 17, mountNamespace: "mnt:[456]", networkNamespace: "net:[123]", mounts: mounts}
	after := value
	after.mounts = strings.Replace(mounts, "/data ro,", "/data rw,", 1)
	return &fakeKernel{before: value, after: after, clock: 1000}
}
func (s *fakeKernel) nowMS() int64 { return s.clock }
func (s *fakeKernel) step(name string) error {
	s.calls = append(s.calls, name)
	if s.failure == name {
		return errors.New("synthetic kernel failure")
	}
	return nil
}
func (s *fakeKernel) noNewPrivileges() error    { return s.step("nnp") }
func (s *fakeKernel) openPayload() (int, error) { return 11, s.step("open") }
func (s *fakeKernel) closePayload(fd int) {
	if fd != 11 {
		panic("unexpected descriptor")
	}
	s.calls = append(s.calls, "close")
}
func (s *fakeKernel) clearReadonly(fd int) error {
	if fd != 11 {
		panic("unexpected descriptor")
	}
	return s.step("promote")
}
func (s *fakeKernel) observe(fd int) (observation, error) {
	if fd != 11 {
		panic("unexpected descriptor")
	}
	s.count++
	s.clock += s.readDelay
	name := "before"
	value := s.before
	if s.count > 1 {
		name, value = "after", s.after
	}
	return value, s.step(name)
}

func TestExactDescriptorTransitionAndReceipt(t *testing.T) {
	system := fixture()
	actual, err := promote(nil, 0, 0, "arm64", []byte(packet), system)
	if err != nil {
		t.Fatal(err)
	}
	want := strings.TrimSuffix(packet, "}") + `,"writable":true}`
	if string(actual) != want {
		t.Fatalf("receipt differs: %s", actual)
	}
	if !reflect.DeepEqual(system.calls, []string{"nnp", "open", "before", "promote", "after", "close"}) {
		t.Fatal(system.calls)
	}
}

func TestRootArgumentsAndArchitectureBeforeAnyKernelEffect(t *testing.T) {
	for _, input := range []struct {
		args      []string
		uid, euid int
		arch      string
	}{
		{[]string{"/bin/sh"}, 0, 0, "amd64"}, {[]string{"--probe"}, 0, 0, "amd64"},
		{nil, 1000, 1000, "amd64"}, {nil, 0, 1000, "amd64"}, {nil, 1000, 0, "amd64"},
		{nil, 0, 0, "386"}, {nil, 0, 0, "aarch64"},
	} {
		system := fixture()
		if _, err := promote(input.args, input.uid, input.euid, input.arch, []byte(packet), system); err == nil || len(system.calls) != 0 {
			t.Fatalf("unsafe preflight accepted: %+v %v", input, system.calls)
		}
	}
}

func TestCanonicalBoundedGrant(t *testing.T) {
	for _, invalid := range []string{"", "null", "{}", packet + "\n", " " + packet, strings.Repeat("x", 2049),
		strings.Replace(packet, `"uid":1000`, `"uid":0`, 1),
		strings.Replace(packet, `"version":1`, `"version":2`, 1),
		strings.Replace(packet, `"projectId":42`, `"projectId":0`, 1),
		strings.Replace(packet, `"mountId":17`, `"mountId":0`, 1),
		strings.Replace(packet, `"device":"7"`, `"device":"07"`, 1),
		strings.Replace(packet, `"inode":"8"`, `"inode":"0"`, 1),
		strings.Replace(packet, `"device":"7"`, `"device":"18446744073709551616"`, 1),
		strings.Replace(packet, `mnt:[456]`, `mnt:[0456]`, 1),
		strings.Replace(packet, `net:[123]`, `net:[123]/data`, 1),
		strings.Replace(packet, `"mountId":17`, `"mountId":17,"mountId":17`, 1),
		strings.Replace(packet, `"version":1`, `"version":1,"path":"/"`, 1),
		strings.Replace(packet, `"issuedAtMs":1000`, `"issuedAtMs":-1`, 1),
		strings.Replace(packet, `"validUntilMs":6000`, `"validUntilMs":1000`, 1),
		strings.Replace(packet, `"validUntilMs":6000`, `"validUntilMs":6001`, 1),
	} {
		system := fixture()
		if _, err := promote(nil, 0, 0, "amd64", []byte(invalid), system); err == nil || len(system.calls) != 0 {
			t.Fatalf("invalid grant reached kernel: %q %v", invalid, system.calls)
		}
	}
}

func TestGrantExpiryBeforeMutationAndBeforeReceipt(t *testing.T) {
	for _, now := range []int64{999, 6000, 100000} {
		system := fixture()
		system.clock = now
		if _, err := promote(nil, 0, 0, "amd64", []byte(packet), system); err == nil || len(system.calls) != 0 {
			t.Fatal("expired/future grant reached kernel", now, system.calls)
		}
	}
	system := fixture()
	system.readDelay = 5000
	if _, err := promote(nil, 0, 0, "amd64", []byte(packet), system); err == nil {
		t.Fatal("late observation allowed mutation")
	}
	for _, call := range system.calls {
		if call == "promote" {
			t.Fatal("expired grant reached mutation")
		}
	}
	system = fixture()
	system.readDelay = 3000
	if result, err := promote(nil, 0, 0, "amd64", []byte(packet), system); err == nil || result != nil {
		t.Fatal("expired post-observation produced receipt")
	}
	if system.count != 2 {
		t.Fatal("expected actual post-transition observation")
	}
}

func TestKernelFailureNeverProducesReceipt(t *testing.T) {
	for _, stage := range []string{"nnp", "open", "before", "promote", "after"} {
		system := fixture()
		system.failure = stage
		if result, err := promote(nil, 0, 0, "amd64", []byte(packet), system); err == nil || result != nil {
			t.Fatalf("%s produced receipt", stage)
		}
		if stage != "nnp" && stage != "open" && system.calls[len(system.calls)-1] != "close" {
			t.Fatalf("descriptor not released after %s", stage)
		}
	}
}

func TestObservationMismatchNeverPromotes(t *testing.T) {
	for _, change := range []func(*observation){
		func(v *observation) { v.device++ }, func(v *observation) { v.inode++ },
		func(v *observation) { v.uid++ }, func(v *observation) { v.mode = 0040777 },
		func(v *observation) { v.project++ }, func(v *observation) { v.xflags = 0 },
		func(v *observation) { v.fdMount++ }, func(v *observation) { v.mountNamespace = "mnt:[999]" },
		func(v *observation) { v.networkNamespace = "net:[999]" },
		func(v *observation) { v.mounts = strings.Replace(mounts, "/data ro,", "/data rw,", 1) },
	} {
		system := fixture()
		change(&system.before)
		if _, err := promote(nil, 0, 0, "amd64", []byte(packet), system); err == nil {
			t.Fatal("changed identity accepted")
		}
		for _, call := range system.calls {
			if call == "promote" {
				t.Fatal("changed identity reached mutation")
			}
		}
	}
}

func TestAliasesPrivilegesStackedAndMissingMountsRefuse(t *testing.T) {
	expected, err := decode([]byte(packet))
	if err != nil {
		t.Fatal(err)
	}
	for _, raw := range []string{"", strings.Repeat("x", 1024*1024+1),
		strings.Replace(mounts, "/ / ro,", "/ / rw,", 1),
		strings.Replace(mounts, "nosuid,", "", 1), strings.Replace(mounts, "nodev,", "", 1), strings.Replace(mounts, "noexec,", "", 1),
		strings.Replace(mounts, "relatime - ext4", "relatime shared:7 - ext4", 1),
		strings.Replace(mounts, " - ext4", " - btrfs", 1),
		mounts + "18 1 0:7 /retrieval /alias ro,nosuid,nodev,noexec - ext4 /dev/loop7 rw\n",
		mounts + "18 17 0:8 / /data/sub ro,nosuid,nodev,noexec - tmpfs tmpfs rw\n",
		mounts + "17 1 0:7 /retrieval/transfer/downloads /data ro,nosuid,nodev,noexec - ext4 /dev/loop7 rw\n",
		strings.Split(mounts, "\n")[0] + "\n",
		strings.Replace(mounts, "/retrieval/transfer/downloads", `/retrieval/../retrieval/transfer/downloads`, 1),
		strings.Replace(mounts, "/retrieval/transfer/downloads", `/retrieval\057downloads`, 1),
		strings.Replace(mounts, "17 1", "017 1", 1),
	} {
		if _, err := topology(raw, expected, true); err == nil {
			t.Fatalf("unsafe topology accepted: %q", raw)
		}
	}
}

func TestPostTransitionPreservesEverythingElse(t *testing.T) {
	for _, change := range []func(*observation){
		func(v *observation) { v.inode++ }, func(v *observation) { v.project++ },
		func(v *observation) { v.mountNamespace = "mnt:[999]" },
		func(v *observation) { v.mounts = strings.Replace(v.mounts, "nodev,", "", 1) },
		func(v *observation) {
			v.mounts = strings.Replace(v.mounts, "- overlay overlay rw", "- overlay overlay rw,other", 1)
		},
	} {
		system := fixture()
		change(&system.after)
		if result, err := promote(nil, 0, 0, "amd64", []byte(packet), system); err == nil || result != nil {
			t.Fatal("changed post-state produced receipt")
		}
	}
}

func TestBoundedReadAndDescriptorMountID(t *testing.T) {
	file := filepath.Join(t.TempDir(), "mountinfo")
	if err := os.WriteFile(file, []byte(mounts), 0600); err != nil {
		t.Fatal(err)
	}
	if raw, err := readFixed(file, int64(len(mounts))); err != nil || raw != mounts {
		t.Fatal("bounded read changed data", err)
	}
	if _, err := readFixed(file, int64(len(mounts)-1)); err == nil {
		t.Fatal("over-budget data accepted")
	}
	if _, err := readFixed(file+"-missing", 4096); err == nil {
		t.Fatal("missing file accepted")
	}
	if _, err := readFixed(filepath.Dir(file), 4096); err == nil {
		t.Fatal("directory read accepted")
	}
	if id, err := mountOfFD("pos:\t0\nmnt_id:\t17\nino:\t8\n"); err != nil || id != 17 {
		t.Fatal("descriptor mount ID lost", err)
	}
	for _, raw := range []string{"", "mnt_id: 0", "mnt_id: 017", "mnt_id: 17 extra", "mnt_id: 17\nmnt_id: 17", "mnt_id:"} {
		if _, err := mountOfFD(raw); err == nil {
			t.Fatalf("invalid descriptor identity accepted: %q", raw)
		}
	}
}

func TestNativeObservationUsesOnlyCapturedDescriptorAndFixedProcFiles(t *testing.T) {
	for _, failAt := range []string{"", "stat", "attributes", "/proc/self/ns/mnt", "/proc/self/ns/net", "/proc/self/mountinfo", "/proc/self/fdinfo/11"} {
		fail := func(stage string) error {
			if failAt == stage {
				return errors.New("synthetic OS refusal")
			}
			return nil
		}
		system := linuxKernel{
			stat: func(fd int, result *unix.Stat_t) error {
				if fd != 11 {
					t.Fatal("descriptor redirected")
				}
				result.Dev, result.Ino, result.Uid, result.Mode = 7, 8, 1000, 0040700
				return fail("stat")
			},
			attributes: func(fd int) (fsAttributes, error) {
				if fd != 11 {
					t.Fatal("project query redirected")
				}
				return fsAttributes{project: 42, xflags: 0x200}, fail("attributes")
			},
			readlink: func(name string) (string, error) {
				values := map[string]string{"/proc/self/ns/mnt": "mnt:[456]", "/proc/self/ns/net": "net:[123]"}
				value, ok := values[name]
				if !ok {
					t.Fatal("unexpected namespace path", name)
				}
				return value, fail(name)
			},
			readFile: func(name string, limit int64) (string, error) {
				switch name {
				case "/proc/self/mountinfo":
					if limit != 1024*1024 {
						t.Fatal("mountinfo budget changed")
					}
					return mounts, fail(name)
				case "/proc/self/fdinfo/11":
					if limit != 4096 {
						t.Fatal("fdinfo budget changed")
					}
					return "mnt_id:\t17\n", fail(name)
				default:
					t.Fatal("unexpected proc path", name)
					return "", nil
				}
			},
		}
		value, err := system.observe(11)
		if failAt != "" {
			if err == nil {
				t.Fatalf("OS failure %s ignored", failAt)
			}
			continue
		}
		expected, err := decode([]byte(packet))
		if err != nil {
			t.Fatal(err)
		}
		if _, err := check(value, expected, true); err != nil {
			t.Fatal("native fields lost", err)
		}
	}
}
