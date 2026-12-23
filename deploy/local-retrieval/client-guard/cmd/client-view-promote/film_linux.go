//go:build linux

package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"os"
	"regexp"
	"strconv"

	"golang.org/x/sys/unix"
)

const (
	filmDirectory = unix.O_RDONLY | unix.O_DIRECTORY | unix.O_NOFOLLOW | unix.O_CLOEXEC
	filmName      = "payload"
	projectFlag   = 0x200
)

var canonicalUUID = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`)

// Sorted fields make the request and the receipt canonical, as for the other roles.
type filmRequest struct {
	GenerationID string `json:"generationId"`
	Grant        grant  `json:"grant"`
}
type filmReceipt struct {
	DirectoryInode string      `json:"directoryInode"`
	Inode          string      `json:"inode"`
	Request        filmRequest `json:"request"`
}

// This role can only create one empty film file: it has no way to promote the client's view.
type filmKernel interface {
	nowMS() int64
	noNewPrivileges() error
	openPayload() (int, error)
	closePayload(int)
	observe(int) (observation, error)
	createFilm(fd int, generation string, expected grant) (directory, file uint64, err error)
}

func decodeFilm(raw []byte) (filmRequest, error) {
	var value filmRequest
	refused := errors.New("film_helper_request_invalid")
	if len(raw) == 0 || len(raw) > 2048 || json.Unmarshal(raw, &value) != nil {
		return value, refused
	}
	canonical, err := json.Marshal(value)
	if err != nil || !bytes.Equal(raw, canonical) {
		return value, refused
	}
	inner, err := json.Marshal(value.Grant)
	if err != nil {
		return value, refused
	}
	if _, err = decode(inner); err != nil || !canonicalUUID.MatchString(value.GenerationID) || !canonicalUUID.MatchString(value.Grant.RequestID) {
		return value, refused
	}
	return value, nil
}

func createFilm(args []string, uid, euid int, arch string, raw []byte, system filmKernel) ([]byte, error) {
	if len(args) != 0 || uid != 0 || euid != 0 || (arch != "amd64" && arch != "arm64") {
		return nil, errors.New("film_helper_preflight_refused")
	}
	request, err := decodeFilm(raw)
	if err != nil {
		return nil, err
	}
	expected := request.Grant
	valid := func() bool { now := system.nowMS(); return expected.IssuedAtMS <= now && now < expected.ValidUntilMS }
	if !valid() {
		return nil, errors.New("film_helper_request_expired")
	}
	if system.noNewPrivileges() != nil {
		return nil, errors.New("film_helper_nnp_failed")
	}
	fd, err := system.openPayload()
	if err != nil {
		return nil, errors.New("film_helper_payload_unavailable")
	}
	defer system.closePayload(fd)
	before, err := system.observe(fd)
	if err != nil {
		return nil, errors.New("film_helper_observation_failed")
	}
	previous, err := check(before, expected, true)
	if err != nil {
		return nil, err
	}
	if !valid() {
		return nil, errors.New("film_helper_request_expired")
	}
	directory, file, err := system.createFilm(fd, request.GenerationID, expected)
	if err != nil {
		return nil, errors.New("film_helper_creation_unconfirmed")
	}
	after, err := system.observe(fd)
	if err != nil {
		return nil, errors.New("film_helper_observation_failed")
	}
	// The client's own view must still be the same and read-only.
	current, err := check(after, expected, true)
	if err != nil {
		return nil, err
	}
	if current != previous || !valid() {
		return nil, errors.New("film_helper_identity_or_expiry_changed")
	}
	return json.Marshal(filmReceipt{strconv.FormatUint(directory, 10), strconv.FormatUint(file, 10), request})
}

// createFilm writes through a private clone of the read-only view. The clone is never attached to a
// folder, so no other process gets a writable view, and it disappears with this process.
func (system linuxKernel) createFilm(fd int, generation string, expected grant) (uint64, uint64, error) {
	clone, err := unix.OpenTree(fd, "", unix.AT_EMPTY_PATH|unix.OPEN_TREE_CLONE|unix.OPEN_TREE_CLOEXEC)
	if err != nil {
		return 0, 0, err
	}
	defer unix.Close(clone)
	if err = unix.MountSetattr(clone, "", unix.AT_EMPTY_PATH, &unix.MountAttr{Attr_clr: unix.MOUNT_ATTR_RDONLY}); err != nil {
		return 0, 0, err
	}
	root, err := unix.Openat(clone, ".", filmDirectory, 0)
	if err != nil {
		return 0, 0, err
	}
	defer unix.Close(root)
	if err = obeyQuota(); err != nil {
		return 0, 0, err
	}
	restore, err := actAs(int(expected.UID))
	if err != nil {
		return 0, 0, err
	}
	defer restore()
	return system.createEmptyFilm(root, generation, expected)
}

// obeyQuota drops CAP_SYS_RESOURCE from this thread: the kernel ignores hard quota limits for a
// process that holds it. The helper needs it for nothing else, so it is never restored.
func obeyQuota() error {
	header := unix.CapUserHeader{Version: unix.LINUX_CAPABILITY_VERSION_3}
	var held [2]unix.CapUserData
	if err := unix.Capget(&header, &held[0]); err != nil {
		return err
	}
	held[0].Effective &^= 1 << unix.CAP_SYS_RESOURCE
	if err := unix.Capset(&header, &held[0]); err != nil {
		return err
	}
	if err := unix.Capget(&header, &held[0]); err != nil {
		return err
	}
	if held[0].Effective&(1<<unix.CAP_SYS_RESOURCE) != 0 {
		return errors.New("film_helper_quota_bypass")
	}
	return nil
}

// actAs gives new files to the client's user. main locks the thread, which carries these ids.
func actAs(id int) (func(), error) {
	restore := func() { _ = unix.Setfsuid(0); _ = unix.Setfsgid(0) }
	_ = unix.Setfsgid(id)
	_ = unix.Setfsuid(id)
	group, groupErr := unix.SetfsgidRetGid(-1)
	user, userErr := unix.SetfsuidRetUid(-1)
	if groupErr != nil || userErr != nil || group != id || user != id {
		restore()
		return nil, errors.New("film_helper_user_unconfirmed")
	}
	return restore, nil
}

// createEmptyFilm completes an interrupted creation and returns the same empty file on a repeat.
// It never truncates, replaces or deletes anything.
func (system linuxKernel) createEmptyFilm(root int, generation string, expected grant) (uint64, uint64, error) {
	if err := unix.Mkdirat(root, generation, 0700); err != nil && err != unix.EEXIST {
		return 0, 0, err
	}
	directory, err := unix.Openat(root, generation, filmDirectory, 0)
	if err != nil {
		return 0, 0, err
	}
	folder := os.NewFile(uintptr(directory), generation)
	defer folder.Close()
	folderStat, err := system.owned(directory, unix.S_IFDIR|0700, expected)
	if err != nil {
		return 0, 0, err
	}
	// Look before writing: a folder with anything else in it is left as it is.
	names, err := folder.Readdirnames(2)
	if err != nil && err != io.EOF {
		return 0, 0, err
	}
	if len(names) > 1 || (len(names) == 1 && names[0] != filmName) {
		return 0, 0, errors.New("film_helper_file_foreign")
	}
	file, err := unix.Openat(directory, filmName, unix.O_RDWR|unix.O_CREAT|unix.O_EXCL|unix.O_NOFOLLOW|unix.O_CLOEXEC, 0600)
	if err == unix.EEXIST {
		file, err = unix.Openat(directory, filmName, unix.O_RDONLY|unix.O_NONBLOCK|unix.O_NOFOLLOW|unix.O_CLOEXEC, 0)
	}
	if err != nil {
		return 0, 0, err
	}
	defer unix.Close(file)
	fileStat, err := system.owned(file, unix.S_IFREG|0600, expected)
	if err != nil {
		return 0, 0, err
	}
	if _, err = folder.Seek(0, io.SeekStart); err != nil {
		return 0, 0, err
	}
	names, err = folder.Readdirnames(2)
	if err != nil || len(names) != 1 || fileStat.Nlink != 1 || fileStat.Size != 0 {
		return 0, 0, errors.New("film_helper_file_foreign")
	}
	for _, handle := range []int{file, directory, root} {
		if err = unix.Fsync(handle); err != nil {
			return 0, 0, err
		}
	}
	return folderStat.Ino, fileStat.Ino, nil
}

func (system linuxKernel) owned(fd int, mode uint32, expected grant) (unix.Stat_t, error) {
	var stat unix.Stat_t
	if err := system.stat(fd, &stat); err != nil {
		return stat, err
	}
	attributes, err := system.attributes(fd)
	if err != nil {
		return stat, err
	}
	device, _ := positive(expected.Device)
	inherits := mode&unix.S_IFMT != unix.S_IFDIR || attributes.xflags&projectFlag != 0
	if stat.Dev != device || stat.Mode != mode || stat.Uid != expected.UID || stat.Gid != expected.UID ||
		attributes.project != expected.ProjectID || !inherits {
		return stat, errors.New("film_helper_object_foreign")
	}
	return stat, nil
}
