//go:build linux

package main

import (
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"strconv"
	"strings"
	"testing"

	"golang.org/x/sys/unix"
)

const generation = "22222222-2222-4222-8222-222222222222"
const filmPacket = `{"generationId":"` + generation + `","grant":` + quotaPacket + `}`

type fakeFilmKernel struct {
	*fakeKernel
	change func()
}

func filmFixture() *fakeFilmKernel {
	system := fixture()
	system.after = system.before
	return &fakeFilmKernel{fakeKernel: system}
}
func (s *fakeFilmKernel) createFilm(fd int, id string, expected grant) (uint64, uint64, error) {
	if fd != 11 || id != generation || expected.UID != 1000 {
		panic("unbound creation")
	}
	if s.change != nil {
		s.change()
	}
	return 12, 13, s.step("create")
}

func TestFilmReceiptEchoesTheRequestAndKeepsTheViewReadonly(t *testing.T) {
	system := filmFixture()
	raw, err := createFilm(nil, 0, 0, "arm64", []byte(filmPacket), system)
	if err != nil || string(raw) != `{"directoryInode":"12","inode":"13","request":`+filmPacket+`}` {
		t.Fatalf("invalid receipt: %s %v", raw, err)
	}
	if !reflect.DeepEqual(system.calls, []string{"nnp", "open", "before", "create", "after", "close"}) {
		t.Fatal(system.calls)
	}
}

func TestFilmRequestRefusedBeforeAnyMutation(t *testing.T) {
	expired := strings.Replace(filmPacket, `"validUntilMs":6000`, `"validUntilMs":999`, 1)
	for name, raw := range map[string]string{
		"empty":         "",
		"promotion":     packet,
		"quota":         quotaPacket,
		"no request id": strings.Replace(filmPacket, `"requestId":"11111111-1111-4111-8111-111111111111",`, "", 1),
		"path":          strings.Replace(filmPacket, generation, "../../../../etc", 1),
		"upper case":    strings.Replace(filmPacket, generation, "22222222-2222-4222-A222-222222222222", 1),
		"unknown field": strings.Replace(filmPacket, `{"generationId"`, `{"a":1,"generationId"`, 1),
		"bad grant":     strings.Replace(filmPacket, `"projectId":42`, `"projectId":0`, 1),
		"expired":       expired,
		"oversized":     filmPacket + strings.Repeat(" ", 2048),
	} {
		system := filmFixture()
		if _, err := createFilm(nil, 0, 0, "amd64", []byte(raw), system); err == nil || len(system.calls) != 0 {
			t.Fatalf("%s: %v %v", name, err, system.calls)
		}
	}
	for _, call := range []func(filmKernel) ([]byte, error){
		func(s filmKernel) ([]byte, error) {
			return createFilm([]string{"x"}, 0, 0, "amd64", []byte(filmPacket), s)
		},
		func(s filmKernel) ([]byte, error) { return createFilm(nil, 1000, 0, "amd64", []byte(filmPacket), s) },
		func(s filmKernel) ([]byte, error) { return createFilm(nil, 0, 1000, "amd64", []byte(filmPacket), s) },
		func(s filmKernel) ([]byte, error) { return createFilm(nil, 0, 0, "riscv64", []byte(filmPacket), s) },
	} {
		system := filmFixture()
		if _, err := call(system); err == nil || len(system.calls) != 0 {
			t.Fatal("preflight accepted")
		}
	}
}

func TestFilmCreationNeedsEveryObservation(t *testing.T) {
	for _, step := range []string{"nnp", "open", "before", "create", "after"} {
		system := filmFixture()
		system.failure = step
		if raw, err := createFilm(nil, 0, 0, "amd64", []byte(filmPacket), system); err == nil || raw != nil {
			t.Fatalf("%s failure accepted", step)
		}
	}
	system := filmFixture()
	system.before.mounts = strings.Replace(mounts, "/data ro,", "/data rw,", 1)
	if _, err := createFilm(nil, 0, 0, "amd64", []byte(filmPacket), system); err == nil || strings.Contains(strings.Join(system.calls, " "), "create") {
		t.Fatal("writable view accepted")
	}
	for name, change := range map[string]func(*fakeFilmKernel){
		"promoted": func(s *fakeFilmKernel) { s.after.mounts = strings.Replace(mounts, "/data ro,", "/data rw,", 1) },
		"replaced": func(s *fakeFilmKernel) { s.after.inode = 9 },
		"expired":  func(s *fakeFilmKernel) { s.clock = 6000 },
	} {
		system := filmFixture()
		system.change = func() { change(system) }
		if _, err := createFilm(nil, 0, 0, "amd64", []byte(filmPacket), system); err == nil {
			t.Fatalf("%s accepted", name)
		}
	}
}

// These tests use a real folder. Only the project attributes are simulated.
func filmRoot(t *testing.T) (linuxKernel, int, string, grant) {
	t.Helper()
	path := t.TempDir()
	root, err := unix.Open(path, filmDirectory, 0)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = unix.Close(root) })
	var stat unix.Stat_t
	if err = unix.Fstat(root, &stat); err != nil {
		t.Fatal(err)
	}
	system := nativeKernel()
	system.attributes = func(int) (fsAttributes, error) { return fsAttributes{xflags: projectFlag, project: 42}, nil }
	return system, root, path, grant{Device: strconv.FormatUint(stat.Dev, 10), ProjectID: 42, UID: uint32(os.Getuid())}
}

func TestEmptyFilmIsCreatedOnceAndRepeated(t *testing.T) {
	system, root, path, expected := filmRoot(t)
	directory, file, err := system.createEmptyFilm(root, generation, expected)
	if err != nil || directory == 0 || file == 0 {
		t.Fatal(directory, file, err)
	}
	info, err := os.Lstat(filepath.Join(path, generation, filmName))
	if err != nil || info.Mode() != 0600 || info.Size() != 0 {
		t.Fatal(info, err)
	}
	again, same, err := system.createEmptyFilm(root, generation, expected)
	if err != nil || again != directory || same != file {
		t.Fatal("repeat changed the identity", err)
	}
}

func TestInterruptedCreationIsCompleted(t *testing.T) {
	system, root, path, expected := filmRoot(t)
	if err := os.Mkdir(filepath.Join(path, generation), 0700); err != nil {
		t.Fatal(err)
	}
	if _, _, err := system.createEmptyFilm(root, generation, expected); err != nil {
		t.Fatal(err)
	}
}

func TestForeignObjectsAreRefusedAndKept(t *testing.T) {
	for name, prepare := range map[string]func(folder string) error{
		"content":     func(f string) error { return os.WriteFile(filepath.Join(f, filmName), []byte("film"), 0600) },
		"permissions": func(f string) error { return os.WriteFile(filepath.Join(f, filmName), nil, 0400) },
		"link":        func(f string) error { return os.Symlink("/etc/passwd", filepath.Join(f, filmName)) },
		"directory":   func(f string) error { return os.Mkdir(filepath.Join(f, filmName), 0700) },
		"extra file":  func(f string) error { return os.WriteFile(filepath.Join(f, "other"), nil, 0600) },
		"open folder": func(f string) error { return os.Chmod(f, 0750) },
		"hard link": func(f string) error {
			if err := os.WriteFile(filepath.Join(f, filmName), nil, 0600); err != nil {
				return err
			}
			return os.Link(filepath.Join(f, filmName), f+"-link")
		},
	} {
		system, root, path, expected := filmRoot(t)
		folder := filepath.Join(path, generation)
		if err := os.Mkdir(folder, 0700); err != nil {
			t.Fatal(err)
		}
		if err := prepare(folder); err != nil {
			t.Fatal(err)
		}
		if _, _, err := system.createEmptyFilm(root, generation, expected); err == nil {
			t.Fatalf("%s accepted", name)
		}
		if _, err := os.Lstat(folder); err != nil {
			t.Fatalf("%s: folder removed", name)
		}
		if _, err := os.Lstat(filepath.Join(folder, filmName)); name == "extra file" && err == nil {
			t.Fatal("a foreign folder was changed")
		}
	}
	system, root, path, expected := filmRoot(t)
	if err := os.Symlink(path, filepath.Join(path, generation)); err != nil {
		t.Fatal(err)
	}
	if _, _, err := system.createEmptyFilm(root, generation, expected); err == nil {
		t.Fatal("linked folder accepted")
	}
}

func TestQuotaBypassIsDropped(t *testing.T) {
	runtime.LockOSThread() // The thread ends with this test, and its reduced set with it.
	header := unix.CapUserHeader{Version: unix.LINUX_CAPABILITY_VERSION_3}
	var held [2]unix.CapUserData
	if err := unix.Capget(&header, &held[0]); err != nil {
		t.Fatal(err)
	}
	if held[0].Effective&(1<<unix.CAP_SYS_RESOURCE) == 0 {
		t.Log("capability already absent: only retrieval-contract proves the refusal on a full quota")
	}
	if err := obeyQuota(); err != nil {
		t.Fatal(err)
	}
	if err := unix.Capget(&header, &held[0]); err != nil || held[0].Effective&(1<<unix.CAP_SYS_RESOURCE) != 0 {
		t.Fatal(held, err)
	}
}

func TestNewFilesBelongToTheClientUser(t *testing.T) {
	if os.Getuid() != 0 {
		t.Skip("needs root, as in the image build")
	}
	runtime.LockOSThread()
	path := t.TempDir()
	for folder, mode := range map[string]os.FileMode{path: 0777, filepath.Dir(path): 0755} {
		if err := os.Chmod(folder, mode); err != nil {
			t.Fatal(err)
		}
	}
	owner := func(name string) uint32 {
		fd, err := unix.Open(filepath.Join(path, name), unix.O_CREAT|unix.O_EXCL|unix.O_RDWR, 0600)
		if err != nil {
			t.Fatal(err)
		}
		defer unix.Close(fd)
		var stat unix.Stat_t
		if err = unix.Fstat(fd, &stat); err != nil || stat.Uid != stat.Gid {
			t.Fatal(stat, err)
		}
		return stat.Uid
	}
	restore, err := actAs(1000)
	if err != nil {
		t.Fatal(err)
	}
	during := owner("during")
	restore()
	if after := owner("after"); during != 1000 || after != 0 {
		t.Fatal(during, after)
	}
}

func TestFilmMustInheritTheProject(t *testing.T) {
	for name, attributes := range map[string]func(int) (fsAttributes, error){
		"foreign project": func(int) (fsAttributes, error) { return fsAttributes{xflags: projectFlag, project: 41}, nil },
		"no inheritance":  func(int) (fsAttributes, error) { return fsAttributes{project: 42}, nil },
		"unreadable":      func(int) (fsAttributes, error) { return fsAttributes{}, errors.New("synthetic") },
	} {
		system, root, _, expected := filmRoot(t)
		system.attributes = attributes
		if _, _, err := system.createEmptyFilm(root, generation, expected); err == nil {
			t.Fatalf("%s accepted", name)
		}
	}
}
