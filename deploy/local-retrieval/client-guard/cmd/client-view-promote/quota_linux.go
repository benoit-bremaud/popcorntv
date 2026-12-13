//go:build linux

package main

import (
	"encoding/json"
	"errors"
	"regexp"
	"runtime"
	"strconv"
	"unsafe"

	"golang.org/x/sys/unix"
)

// The read role's interface deliberately has no mount/project/quota setter.
type quotaKernel interface {
	nowMS() int64
	noNewPrivileges() error
	openPayload() (int, error)
	closePayload(int)
	observe(int) (observation, error)
	projectQuota(int, uint32) (quotaValues, error)
}
type quotaValues struct {
	blockHard, blockSoft, space, inodeHard, inodeSoft, inodes, blockTime, inodeTime uint64
	valid                                                                           uint32
}
type quotaReading struct {
	Device         string `json:"device"`
	HardBytes      string `json:"hardBytes"`
	HardInodes     string `json:"hardInodes"`
	InspectionOnly bool   `json:"inspectionOnly"`
	ProjectID      uint32 `json:"projectId"`
	SoftBytes      string `json:"softBytes"`
	SoftInodes     string `json:"softInodes"`
	UsedBytes      string `json:"usedBytes"`
	UsedInodes     string `json:"usedInodes"`
}
type quotaReceipt struct {
	InspectionOnly bool         `json:"inspectionOnly"`
	Reading        quotaReading `json:"reading"`
	Request        grant        `json:"request"`
}

func (linuxKernel) projectQuota(fd int, project uint32) (quotaValues, error) {
	var value quotaValues
	if unsafe.Sizeof(value) != 72 || unsafe.Offsetof(value.valid) != 64 {
		return value, errors.New("quota_helper_abi_invalid")
	}
	// Linux quotactl_fd(fd, QCMD(Q_GETQUOTA, PRJQUOTA), project, &dqblk).
	// No path, quota command or pointer comes from the caller.
	status, _, errno := unix.Syscall6(unix.SYS_QUOTACTL_FD, uintptr(fd), uintptr(0x80000702), uintptr(project), uintptr(unsafe.Pointer(&value)), 0, 0)
	runtime.KeepAlive(&value)
	if errno != 0 {
		return value, errno
	}
	if status != 0 {
		return value, errors.New("quota_helper_get_unconfirmed")
	}
	if value.valid&15 != 15 {
		return value, errors.New("quota_helper_fields_missing")
	}
	return value, nil
}

func readQuota(args []string, uid, euid int, arch string, raw []byte, system quotaKernel) ([]byte, error) {
	return readQuotaForView(args, uid, euid, arch, raw, system, false)
}

func readReadonlyQuota(args []string, uid, euid int, arch string, raw []byte, system quotaKernel) ([]byte, error) {
	return readQuotaForView(args, uid, euid, arch, raw, system, true)
}

// The binary's fixed build role selects phase; the wire request cannot select or change it.
func readQuotaForView(args []string, uid, euid int, arch string, raw []byte, system quotaKernel, readonly bool) ([]byte, error) {
	if len(args) != 0 || uid != 0 || euid != 0 || (arch != "amd64" && arch != "arm64") {
		return nil, errors.New("quota_helper_preflight_refused")
	}
	expected, err := decode(raw)
	if err != nil {
		return nil, err
	}
	if !regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`).MatchString(expected.RequestID) {
		return nil, errors.New("quota_helper_request_invalid")
	}
	valid := func() bool { now := system.nowMS(); return expected.IssuedAtMS <= now && now < expected.ValidUntilMS }
	if !valid() {
		return nil, errors.New("quota_helper_request_expired")
	}
	if system.noNewPrivileges() != nil {
		return nil, errors.New("quota_helper_nnp_failed")
	}
	fd, err := system.openPayload()
	if err != nil {
		return nil, errors.New("quota_helper_payload_unavailable")
	}
	defer system.closePayload(fd)
	before, err := system.observe(fd)
	if err != nil {
		return nil, errors.New("quota_helper_observation_failed")
	}
	previous, err := check(before, expected, readonly)
	if err != nil {
		return nil, err
	}
	if !valid() {
		return nil, errors.New("quota_helper_request_expired")
	}
	value, err := system.projectQuota(fd, expected.ProjectID)
	if err != nil {
		return nil, errors.New("quota_helper_get_failed")
	}
	const maximum = uint64(1<<63 - 1)
	if value.valid&15 != 15 || value.blockHard > maximum/1024 || value.blockSoft > maximum/1024 || value.space > maximum || value.inodeHard > maximum || value.inodeSoft > maximum || value.inodes > maximum {
		return nil, errors.New("quota_helper_quantity_invalid")
	}
	after, err := system.observe(fd)
	if err != nil {
		return nil, errors.New("quota_helper_observation_failed")
	}
	current, err := check(after, expected, readonly)
	if err != nil {
		return nil, err
	}
	if current != previous || !valid() {
		return nil, errors.New("quota_helper_identity_or_expiry_changed")
	}
	text := func(value uint64) string { return strconv.FormatUint(value, 10) }
	return json.Marshal(quotaReceipt{true, quotaReading{expected.Device, text(value.blockHard * 1024), text(value.inodeHard), true, expected.ProjectID, text(value.blockSoft * 1024), text(value.inodeSoft), text(value.space), text(value.inodes)}, expected})
}
