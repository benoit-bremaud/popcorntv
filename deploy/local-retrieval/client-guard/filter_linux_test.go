//go:build linux

package main

import (
	"encoding/binary"
	"errors"
	"reflect"
	"testing"

	"golang.org/x/sys/unix"
)

// Interpret the emitted classic BPF subset without installing any process filter.
func evaluate(t *testing.T, filter []unix.SockFilter, arch, number uint32, request uint64) uint32 {
	t.Helper()
	data := make([]byte, 64)
	binary.LittleEndian.PutUint32(data, number)
	binary.LittleEndian.PutUint32(data[4:], arch)
	binary.LittleEndian.PutUint64(data[24:], request)
	var accumulator uint32
	for pc := 0; pc < len(filter); pc++ {
		instruction := filter[pc]
		switch instruction.Code {
		case 0x20: // LD W ABS
			if instruction.K > 60 || instruction.K%4 != 0 {
				t.Fatal("invalid seccomp-data offset")
			}
			accumulator = binary.LittleEndian.Uint32(data[instruction.K:])
		case 0x15, 0x45: // JMP JEQ K, JMP JSET K
			matches := accumulator == instruction.K
			if instruction.Code == 0x45 {
				matches = accumulator&instruction.K != 0
			}
			if matches {
				pc += int(instruction.Jt)
			} else {
				pc += int(instruction.Jf)
			}
		case 0x06: // RET K
			return instruction.K
		default:
			t.Fatalf("unsupported filter instruction %x", instruction.Code)
		}
	}
	t.Fatal("filter fell through without a return")
	return 0
}

func TestQuotaFilter(t *testing.T) {
	for _, abi := range []struct {
		name                               string
		arch, ioctl, quotactl, read, write uint32
	}{
		{"amd64", 0xc000003e, 16, 179, 0, 1},
		{"arm64", 0xc00000b7, 29, 60, 63, 64},
	} {
		t.Run(abi.name, func(t *testing.T) {
			filter, err := quotaFilter(abi.name)
			if err != nil {
				t.Fatal(err)
			}
			// Independently specified syscall ABI values and exact kernel result words.
			for _, number := range []uint32{abi.quotactl, 425, 426, 427, 443, 469} {
				if got := evaluate(t, filter, abi.arch, number, 0); got != 0x00050001 {
					t.Errorf("syscall %d: got %x, want EPERM", number, got)
				}
			}
			for _, request := range []uint64{0x401c5820, 0x40086602, 0x40046602} {
				for _, high := range []uint64{0, 1 << 32, 0xffffffff00000000} {
					if got := evaluate(t, filter, abi.arch, abi.ioctl, high|request); got != 0x00050001 {
						t.Errorf("ioctl %x: got %x, want EPERM", high|request, got)
					}
				}
			}
			// Reads of flags/project state and unrelated ioctls remain subject to Docker's filter.
			for _, request := range []uint64{0, 0x801c581f, 0x80086601, 0x40086603} {
				if got := evaluate(t, filter, abi.arch, abi.ioctl, request); got != 0x7fff0000 {
					t.Errorf("unrelated ioctl %x: got %x, want supplemental ALLOW", request, got)
				}
			}
			for _, number := range []uint32{abi.read, abi.write, 424, 428, 442, 444, 468, 470} {
				if got := evaluate(t, filter, abi.arch, number, 0x401c5820); got != 0x7fff0000 {
					t.Errorf("normal syscall %d: got %x", number, got)
				}
			}
			for _, foreign := range []uint32{0, 0x40000003, abi.arch ^ 1, abi.arch ^ 0x40000000} {
				if got := evaluate(t, filter, foreign, abi.write, 0); got != 0x80000000 {
					t.Errorf("foreign arch %x: got %x, want KILL_PROCESS", foreign, got)
				}
			}
			if abi.name == "amd64" {
				for _, number := range []uint32{0x40000000, 0x40000010, 0x400001d5, 0xffffffff} {
					if got := evaluate(t, filter, abi.arch, number, 0); got != 0x80000000 {
						t.Errorf("x32 syscall %x: got %x", number, got)
					}
				}
			}
		})
	}
	for _, arch := range []string{"", "386", "arm", "ppc64", "riscv64", "AMD64"} {
		if filter, err := quotaFilter(arch); err == nil || filter != nil {
			t.Errorf("unsupported arch %q accepted", arch)
		}
	}
}

type fakeSystem struct {
	calls   []string
	failure string
}

func (s *fakeSystem) step(name string) error {
	s.calls = append(s.calls, name)
	if s.failure == name {
		return errors.New("boundary failure")
	}
	return nil
}
func (s *fakeSystem) sandbox() error { return s.step("sandbox") }
func (s *fakeSystem) install(filter []unix.SockFilter) error {
	if len(filter) == 0 {
		return errors.New("empty filter")
	}
	return s.step("install")
}
func (s *fakeSystem) execInit() error { return s.step("exec") }

func TestStartupOrderingAndRefusals(t *testing.T) {
	for _, failure := range []string{"", "sandbox", "install", "exec"} {
		system := &fakeSystem{failure: failure}
		err := start(nil, 1000, 1000, "amd64", system)
		want := []string{"sandbox", "install", "exec"}
		if failure == "sandbox" {
			want = want[:1]
		}
		if failure == "install" {
			want = want[:2]
		}
		if (err != nil) != (failure != "") || !reflect.DeepEqual(system.calls, want) {
			t.Errorf("failure %q: err=%v calls=%v", failure, err, system.calls)
		}
	}
	for _, input := range []struct {
		args      []string
		uid, euid int
		arch      string
	}{
		{[]string{"/bin/sh"}, 1000, 1000, "amd64"},
		{[]string{"--probe"}, 1000, 1000, "amd64"},
		{[]string{""}, 1000, 1000, "amd64"},
		{nil, 0, 0, "amd64"},
		{nil, 0, 1000, "amd64"},
		{nil, 1000, 0, "amd64"},
		{nil, 1000, 1001, "amd64"},
		{nil, 1000, 1000, "386"},
	} {
		system := &fakeSystem{}
		if err := start(input.args, input.uid, input.euid, input.arch, system); err == nil || len(system.calls) != 0 {
			t.Errorf("unsafe startup reached OS boundary: %+v calls=%v", input, system.calls)
		}
	}
}

func TestInstallRequiresExactZero(t *testing.T) {
	if err := installResult(0, 0); err != nil {
		t.Fatal(err)
	}
	for _, result := range []uintptr{1, 12345, ^uintptr(0)} {
		if err := installResult(result, 0); err == nil {
			t.Errorf("nonzero TSYNC result %d accepted", result)
		}
	}
	if err := installResult(0, unix.EACCES); err == nil {
		t.Fatal("errno accepted")
	}
}

func TestLinuxSandboxPreflight(t *testing.T) {
	for _, scenario := range []struct {
		nnp, mode int
		failAt    int
		wantError bool
	}{
		{1, 2, 0, false},
		{0, 2, 0, true},
		{2, 2, 0, true},
		{1, 0, 0, true},
		{1, 1, 0, true},
		{1, 2, unix.PR_GET_NO_NEW_PRIVS, true},
		{1, 2, unix.PR_GET_SECCOMP, true},
	} {
		system := linuxSystem{prctl: func(option int, a, b, c, d uintptr) (int, error) {
			if a|b|c|d != 0 {
				t.Fatal("unexpected prctl arguments")
			}
			if option == scenario.failAt {
				return 0, unix.EACCES
			}
			switch option {
			case unix.PR_GET_NO_NEW_PRIVS:
				return scenario.nnp, nil
			case unix.PR_GET_SECCOMP:
				return scenario.mode, nil
			default:
				t.Fatalf("unexpected prctl %d", option)
				return 0, nil
			}
		}}
		if err := system.sandbox(); (err != nil) != scenario.wantError {
			t.Errorf("scenario %+v: %v", scenario, err)
		}
	}
}

func TestLinuxFilterInstallation(t *testing.T) {
	filter, err := quotaFilter("amd64")
	if err != nil {
		t.Fatal(err)
	}
	for _, result := range []uintptr{0, 1, ^uintptr(0)} {
		called := false
		system := linuxSystem{load: func(program *unix.SockFprog) (uintptr, unix.Errno) {
			called = true
			if program.Len != uint16(len(filter)) || program.Filter != &filter[0] {
				t.Fatal("filter pointer or length changed")
			}
			return result, 0
		}}
		if err := system.install(filter); !called || (err != nil) != (result != 0) {
			t.Errorf("installation result %d: called=%v err=%v", result, called, err)
		}
	}
	for _, invalid := range [][]unix.SockFilter{nil, {}, make([]unix.SockFilter, 4097)} {
		system := linuxSystem{load: func(*unix.SockFprog) (uintptr, unix.Errno) {
			t.Fatal("invalid filter reached kernel")
			return 0, 0
		}}
		if err := system.install(invalid); err == nil {
			t.Fatal("invalid filter accepted")
		}
	}
}

func TestExecAlwaysUsesFixedInit(t *testing.T) {
	for _, failure := range []error{nil, unix.ENOENT} {
		called := false
		env := []string{"UMASK=077"}
		system := linuxSystem{
			environment: env,
			exec: func(path string, args, environment []string) error {
				called = true
				if path != "/init" || !reflect.DeepEqual(args, []string{"/init"}) || !reflect.DeepEqual(environment, env) {
					t.Fatal("exec boundary redirected")
				}
				return failure
			},
		}
		// Successful exec cannot return; even a spurious nil return stays a startup failure.
		if err := system.execInit(); err == nil || !called {
			t.Fatal("return from exec accepted")
		}
	}
}
