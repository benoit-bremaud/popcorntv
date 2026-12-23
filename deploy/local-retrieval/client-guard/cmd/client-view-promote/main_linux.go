//go:build linux

package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"time"
	"unsafe"

	"golang.org/x/sys/unix"
)

// Sorted fields make the bounded cross-language request and receipt canonical.
var operation = "promote"

type grant struct {
	Device           string `json:"device"`
	Inode            string `json:"inode"`
	IssuedAtMS       int64  `json:"issuedAtMs"`
	MountID          uint64 `json:"mountId"`
	MountNamespace   string `json:"mountNamespace"`
	NetworkNamespace string `json:"networkNamespace"`
	ProjectID        uint32 `json:"projectId"`
	RequestID        string `json:"requestId,omitempty"`
	UID              uint32 `json:"uid"`
	ValidUntilMS     int64  `json:"validUntilMs"`
	Version          int    `json:"version"`
}
type receipt struct {
	grant
	Writable bool `json:"writable"`
}

func positive(raw string) (uint64, error) {
	value, err := strconv.ParseUint(raw, 10, 64)
	if err != nil || value == 0 || strconv.FormatUint(value, 10) != raw {
		return 0, errors.New("view_helper_integer_invalid")
	}
	return value, nil
}

func decode(raw []byte) (grant, error) {
	var value grant
	if len(raw) == 0 || len(raw) > 2048 || json.Unmarshal(raw, &value) != nil {
		return value, errors.New("view_helper_grant_invalid")
	}
	canonical, err := json.Marshal(value)
	_, devErr := positive(value.Device)
	_, inoErr := positive(value.Inode)
	if err != nil || !bytes.Equal(raw, canonical) || devErr != nil || inoErr != nil || value.Version != 1 ||
		value.MountID == 0 || value.MountID > 9007199254740991 || value.ProjectID == 0 || value.UID == 0 ||
		value.IssuedAtMS < 0 || value.ValidUntilMS > 9007199254740991 || value.ValidUntilMS <= value.IssuedAtMS || value.ValidUntilMS-value.IssuedAtMS > 5000 ||
		!regexp.MustCompile(`^mnt:\[[1-9][0-9]{0,19}\]$`).MatchString(value.MountNamespace) ||
		!regexp.MustCompile(`^net:\[[1-9][0-9]{0,19}\]$`).MatchString(value.NetworkNamespace) {
		return value, errors.New("view_helper_grant_invalid")
	}
	return value, nil
}

func mountPath(raw string) (string, error) {
	var result strings.Builder
	for index := 0; index < len(raw); index++ {
		if raw[index] != '\\' {
			result.WriteByte(raw[index])
			continue
		}
		if index+4 > len(raw) {
			return "", errors.New("view_helper_mount_path_invalid")
		}
		replacements := map[string]byte{"040": ' ', "011": '\t', "012": '\n', "134": '\\'}
		value, ok := replacements[raw[index+1:index+4]]
		if !ok {
			return "", errors.New("view_helper_mount_path_invalid")
		}
		result.WriteByte(value)
		index += 3
	}
	value := result.String()
	if !strings.HasPrefix(value, "/") || strings.HasPrefix(value, "//") || path.Clean(value) != value {
		return "", errors.New("view_helper_mount_path_invalid")
	}
	return value, nil
}

func overlap(left, right string) bool {
	return left == right || left == "/" || right == "/" || strings.HasPrefix(left, right+"/") || strings.HasPrefix(right, left+"/")
}

// Keep the full topology for before/after comparison, replacing only /data's ro/rw token.
func topology(raw string, expected grant, readonly bool) (string, error) {
	if len(raw) == 0 || len(raw) > 1024*1024 {
		return "", errors.New("view_helper_mount_budget")
	}
	lines := strings.Split(strings.TrimSuffix(raw, "\n"), "\n")
	if len(lines) > 512 {
		return "", errors.New("view_helper_mount_budget")
	}
	device, _ := positive(expected.Device)
	deviceText := fmt.Sprintf("%d:%d", unix.Major(device), unix.Minor(device))
	seen := make(map[uint64]bool)
	roots, payloads := 0, 0
	for index, line := range lines {
		fields := strings.Split(line, " ")
		separator := -1
		for i, field := range fields {
			if field == "-" {
				if separator != -1 {
					return "", errors.New("view_helper_mount_invalid")
				}
				separator = i
			}
			if field == "" {
				return "", errors.New("view_helper_mount_invalid")
			}
		}
		if separator < 6 || len(fields) != separator+4 {
			return "", errors.New("view_helper_mount_invalid")
		}
		id, err := positive(fields[0])
		_, parentErr := positive(fields[1])
		if err != nil || parentErr != nil || seen[id] || !regexp.MustCompile(`^[0-9]+:[0-9]+$`).MatchString(fields[2]) {
			return "", errors.New("view_helper_mount_invalid")
		}
		seen[id] = true
		root, err := mountPath(fields[3])
		if err != nil {
			return "", err
		}
		target, err := mountPath(fields[4])
		if err != nil {
			return "", err
		}
		options := strings.Split(fields[5], ",")
		flags := make(map[string]bool)
		for _, flag := range options {
			if flag == "" || flags[flag] {
				return "", errors.New("view_helper_mount_invalid")
			}
			flags[flag] = true
		}
		if flags["ro"] == flags["rw"] {
			return "", errors.New("view_helper_mount_invalid")
		}
		if target == "/" {
			roots++
			if !flags["ro"] {
				return "", errors.New("view_helper_root_writable")
			}
		}
		if target == "/data" || strings.HasPrefix(target, "/data/") || (fields[2] == deviceText && overlap(root, "/retrieval/transfer")) {
			if target != "/data" || root != "/retrieval/transfer/downloads" || fields[2] != deviceText || id != expected.MountID ||
				separator != 6 || (fields[separator+1] != "ext4" && fields[separator+1] != "xfs") ||
				!flags["nosuid"] || !flags["nodev"] || !flags["noexec"] || flags["ro"] != readonly {
				return "", errors.New("view_helper_payload_view_invalid")
			}
			payloads++
			for i, flag := range options {
				if flag == "ro" || flag == "rw" {
					options[i] = "VIEW_MODE"
				}
			}
			fields[5] = strings.Join(options, ",")
			lines[index] = strings.Join(fields, " ")
		}
	}
	if roots != 1 || payloads != 1 {
		return "", errors.New("view_helper_mount_missing_or_stacked")
	}
	return strings.Join(lines, "\n"), nil
}

type observation struct {
	device, inode                            uint64
	uid, mode, project, xflags               uint32
	fdMount                                  uint64
	mountNamespace, networkNamespace, mounts string
}
type kernel interface {
	nowMS() int64
	noNewPrivileges() error
	openPayload() (int, error)
	closePayload(int)
	observe(int) (observation, error)
	clearReadonly(int) error
}

func check(value observation, expected grant, readonly bool) (string, error) {
	device, _ := positive(expected.Device)
	inode, _ := positive(expected.Inode)
	if value.device != device || value.inode != inode || value.uid != expected.UID || value.mode != unix.S_IFDIR|0700 ||
		value.project != expected.ProjectID || value.xflags&0x200 == 0 || value.fdMount != expected.MountID ||
		value.mountNamespace != expected.MountNamespace || value.networkNamespace != expected.NetworkNamespace {
		return "", errors.New("view_helper_identity_changed")
	}
	return topology(value.mounts, expected, readonly)
}

func promote(args []string, uid, euid int, arch string, raw []byte, system kernel) ([]byte, error) {
	if len(args) != 0 || uid != 0 || euid != 0 || (arch != "amd64" && arch != "arm64") {
		return nil, errors.New("view_helper_preflight_refused")
	}
	expected, err := decode(raw)
	if err != nil {
		return nil, err
	}
	if expected.RequestID != "" {
		return nil, errors.New("view_helper_role_invalid")
	}
	valid := func() bool { now := system.nowMS(); return expected.IssuedAtMS <= now && now < expected.ValidUntilMS }
	if !valid() {
		return nil, errors.New("view_helper_grant_expired")
	}
	if system.noNewPrivileges() != nil {
		return nil, errors.New("view_helper_nnp_failed")
	}
	fd, err := system.openPayload()
	if err != nil {
		return nil, errors.New("view_helper_payload_unavailable")
	}
	defer system.closePayload(fd)
	before, err := system.observe(fd)
	if err != nil {
		return nil, errors.New("view_helper_observation_failed")
	}
	previous, err := check(before, expected, true)
	if err != nil {
		return nil, err
	}
	if !valid() {
		return nil, errors.New("view_helper_grant_expired")
	}
	if system.clearReadonly(fd) != nil {
		return nil, errors.New("view_helper_transition_unconfirmed")
	}
	after, err := system.observe(fd)
	if err != nil {
		return nil, errors.New("view_helper_observation_failed")
	}
	current, err := check(after, expected, false)
	if err != nil {
		return nil, err
	}
	if current != previous {
		return nil, errors.New("view_helper_topology_changed")
	}
	if !valid() {
		return nil, errors.New("view_helper_grant_expired")
	}
	return json.Marshal(receipt{grant: expected, Writable: true})
}

type fsAttributes struct {
	xflags, extsize, nextents, project, cowextsize uint32
	pad                                            [8]byte
}
type linuxKernel struct {
	stat       func(int, *unix.Stat_t) error
	attributes func(int) (fsAttributes, error)
	readlink   func(string) (string, error)
	readFile   func(string, int64) (string, error)
}

func nativeKernel() linuxKernel {
	return linuxKernel{stat: unix.Fstat, attributes: projectAttributes, readlink: os.Readlink, readFile: readFixed}
}

func (linuxKernel) nowMS() int64 { return time.Now().UnixMilli() }

func (linuxKernel) noNewPrivileges() error { return unix.Prctl(unix.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) }
func (linuxKernel) openPayload() (int, error) {
	return unix.Open("/data", unix.O_RDONLY|unix.O_DIRECTORY|unix.O_NOFOLLOW|unix.O_CLOEXEC, 0)
}
func (linuxKernel) closePayload(fd int) { _ = unix.Close(fd) }
func (linuxKernel) clearReadonly(fd int) error {
	return unix.MountSetattr(fd, "", unix.AT_EMPTY_PATH, &unix.MountAttr{Attr_clr: unix.MOUNT_ATTR_RDONLY})
}

func readFixed(path string, limit int64) (string, error) {
	file, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, limit+1))
	if err != nil || int64(len(data)) > limit {
		return "", errors.New("view_helper_observation_budget")
	}
	return string(data), nil
}
func projectAttributes(fd int) (fsAttributes, error) {
	var attrs fsAttributes
	if unsafe.Sizeof(attrs) != 28 || unsafe.Offsetof(attrs.project) != 12 {
		return attrs, errors.New("view_helper_abi_invalid")
	}
	_, _, errno := unix.Syscall(unix.SYS_IOCTL, uintptr(fd), 0x801c581f, uintptr(unsafe.Pointer(&attrs)))
	runtime.KeepAlive(&attrs)
	if errno != 0 {
		return attrs, errno
	}
	return attrs, nil
}

func mountOfFD(info string) (uint64, error) {
	var id uint64
	count := 0
	for _, line := range strings.Split(info, "\n") {
		fields := strings.Fields(line)
		if len(fields) == 0 || fields[0] != "mnt_id:" {
			continue
		}
		count++
		if len(fields) != 2 {
			return 0, errors.New("view_helper_fd_mount_invalid")
		}
		var err error
		id, err = positive(fields[1])
		if err != nil {
			return 0, err
		}
	}
	if count != 1 {
		return 0, errors.New("view_helper_fd_mount_invalid")
	}
	return id, nil
}

func (system linuxKernel) observe(fd int) (observation, error) {
	var result observation
	var stat unix.Stat_t
	if err := system.stat(fd, &stat); err != nil {
		return result, err
	}
	result.device, result.inode, result.uid, result.mode = stat.Dev, stat.Ino, stat.Uid, stat.Mode
	attrs, err := system.attributes(fd)
	if err != nil {
		return result, err
	}
	result.project, result.xflags = attrs.project, attrs.xflags
	result.mountNamespace, err = system.readlink("/proc/self/ns/mnt")
	if err != nil {
		return result, err
	}
	result.networkNamespace, err = system.readlink("/proc/self/ns/net")
	if err != nil {
		return result, err
	}
	result.mounts, err = system.readFile("/proc/self/mountinfo", 1024*1024)
	if err != nil {
		return result, err
	}
	info, err := system.readFile("/proc/self/fdinfo/"+strconv.Itoa(fd), 4096)
	if err != nil {
		return result, err
	}
	result.fdMount, err = mountOfFD(info)
	return result, err
}

func main() {
	// This process is separate from the non-root client's inherited quota guard.
	timer := time.AfterFunc(5*time.Second, func() { os.Exit(1) })
	defer timer.Stop()
	runtime.LockOSThread()
	raw, err := io.ReadAll(io.LimitReader(os.Stdin, 2049))
	if err == nil {
		var result []byte
		switch operation {
		case "promote":
			result, err = promote(os.Args[1:], os.Getuid(), os.Geteuid(), runtime.GOARCH, raw, nativeKernel())
		case "quota-readonly":
			result, err = readReadonlyQuota(os.Args[1:], os.Getuid(), os.Geteuid(), runtime.GOARCH, raw, nativeKernel())
		case "quota-read":
			result, err = readQuota(os.Args[1:], os.Getuid(), os.Geteuid(), runtime.GOARCH, raw, nativeKernel())
		case "film-create":
			result, err = createFilm(os.Args[1:], os.Getuid(), os.Geteuid(), runtime.GOARCH, raw, nativeKernel())
		default:
			err = errors.New("view_helper_role_invalid")
		}
		if err == nil {
			if _, err = os.Stdout.Write(result); err == nil {
				return
			}
		}
	}
	fmt.Fprintln(os.Stderr, "view_helper_refused")
	os.Exit(1)
}
