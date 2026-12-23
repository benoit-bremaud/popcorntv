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
	hardBytes, softBytes, usedBytes, hardInodes, softInodes, usedInodes uint64
}

// struct fs_disk_quota of <linux/dqblk_xfs.h>, block counts in 512-byte units. ext4 answers it too.
type diskQuota struct {
	version, flags                                             int8
	fieldMask                                                  uint16
	id                                                         uint32
	blockHard, blockSoft, inodeHard, inodeSoft, blocks, inodes uint64
	inodeTimer, blockTimer                                     int32
	inodeWarnings, blockWarnings                               uint16
	inodeTimerHigh, blockTimerHigh, realtimeTimerHigh, _       int8
	realtimeHard, realtimeSoft, realtimeBlocks                 uint64
	realtimeTimer                                              int32
	realtimeWarnings                                           uint16
	_                                                          int16
	_                                                          [8]byte
}

// values accepts only the answer for this project quota and converts block counts to bytes.
func (quota diskQuota) values(project uint32) (quotaValues, error) {
	const version, projectQuota, unit = 1, 2, 512
	const maximum = uint64(1<<63 - 1)
	if quota.version != version || quota.flags != projectQuota || quota.id != project {
		return quotaValues{}, errors.New("quota_helper_answer_invalid")
	}
	if quota.blockHard > maximum/unit || quota.blockSoft > maximum/unit || quota.blocks > maximum/unit ||
		quota.inodeHard > maximum || quota.inodeSoft > maximum || quota.inodes > maximum {
		return quotaValues{}, errors.New("quota_helper_quantity_invalid")
	}
	return quotaValues{quota.blockHard * unit, quota.blockSoft * unit, quota.blocks * unit, quota.inodeHard, quota.inodeSoft, quota.inodes}, nil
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
	var quota diskQuota
	if unsafe.Sizeof(quota) != 112 || unsafe.Offsetof(quota.blocks) != 40 {
		return quotaValues{}, errors.New("quota_helper_abi_invalid")
	}
	// Linux quotactl_fd(fd, QCMD(Q_XGETQUOTA, PRJQUOTA), project, &quota). Q_GETQUOTA is refused
	// with EROFS on a readonly view, which is the view before promotion (#571).
	// No path, quota command or pointer comes from the caller.
	status, _, errno := unix.Syscall6(unix.SYS_QUOTACTL_FD, uintptr(fd), uintptr(0x580302), uintptr(project), uintptr(unsafe.Pointer(&quota)), 0, 0)
	runtime.KeepAlive(&quota)
	if errno != 0 {
		return quotaValues{}, errno
	}
	if status != 0 {
		return quotaValues{}, errors.New("quota_helper_get_unconfirmed")
	}
	return quota.values(project)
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
	return json.Marshal(quotaReceipt{true, quotaReading{expected.Device, text(value.hardBytes), text(value.hardInodes), true, expected.ProjectID, text(value.softBytes), text(value.softInodes), text(value.usedBytes), text(value.usedInodes)}, expected})
}
