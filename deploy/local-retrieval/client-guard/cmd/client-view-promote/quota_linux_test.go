//go:build linux

package main

import (
	"encoding/json"
	"errors"
	"reflect"
	"strings"
	"testing"
)

const quotaPacket = `{"device":"7","inode":"8","issuedAtMs":1000,"mountId":17,"mountNamespace":"mnt:[456]","networkNamespace":"net:[123]","projectId":42,"requestId":"11111111-1111-4111-8111-111111111111","uid":1000,"validUntilMs":6000,"version":1}`

type fakeQuotaKernel struct {
	*fakeKernel
	value  quotaValues
	deny   bool
	change func()
}

func quotaFixture() *fakeQuotaKernel {
	system := fixture()
	system.before = system.after
	return &fakeQuotaKernel{fakeKernel: system, value: quotaValues{blockHard: 4, blockSoft: 4, space: 2049, inodeHard: 100, inodeSoft: 100, inodes: 3, valid: 15}}
}
func (s *fakeQuotaKernel) projectQuota(fd int, project uint32) (quotaValues, error) {
	if fd != 11 || project != 42 {
		panic("unbound quota GET")
	}
	s.calls = append(s.calls, "get-quota")
	if s.change != nil {
		s.change()
	}
	if s.deny {
		return quotaValues{}, errors.New("synthetic GET denied")
	}
	return s.value, nil
}

func TestReadonlyQuotaExactReceiptWithoutPromotion(t *testing.T) {
	system := quotaFixture()
	raw, err := readQuota(nil, 0, 0, "arm64", []byte(quotaPacket), system)
	if err != nil {
		t.Fatal(err)
	}
	var result quotaReceipt
	if json.Unmarshal(raw, &result) != nil || !result.InspectionOnly || !result.Reading.InspectionOnly || result.Reading.HardBytes != "4096" || result.Reading.UsedBytes != "2049" || result.Request.RequestID != "11111111-1111-4111-8111-111111111111" {
		t.Fatalf("invalid receipt: %s", raw)
	}
	if !reflect.DeepEqual(system.calls, []string{"nnp", "open", "before", "get-quota", "after", "close"}) {
		t.Fatal(system.calls)
	}
}
func TestQuotaRoleCannotUsePromotionPacketAndReverse(t *testing.T) {
	system := quotaFixture()
	if _, err := readQuota(nil, 0, 0, "amd64", []byte(packet), system); err == nil || len(system.calls) != 0 {
		t.Fatal("quota read accepted promotion request")
	}
	if _, err := promote(nil, 0, 0, "amd64", []byte(quotaPacket), system.fakeKernel); err == nil || len(system.calls) != 0 {
		t.Fatal("promotion accepted quota request")
	}
	for _, raw := range []string{strings.Replace(quotaPacket, "4111", "1111", 1), strings.Replace(quotaPacket, `"version":1`, `"path":"/","version":1`, 1), quotaPacket + "\n"} {
		if _, err := readQuota(nil, 0, 0, "amd64", []byte(raw), system); err == nil {
			t.Fatal("invalid request accepted")
		}
	}
}
func TestQuotaReadPreflightAndFailureNeverPromote(t *testing.T) {
	for _, kind := range []string{"args", "uid", "arch", "clock", "nnp", "open", "before", "get", "after", "project", "readonly", "overflow", "fields", "drift", "late"} {
		t.Run(kind, func(t *testing.T) {
			system := quotaFixture()
			var args []string
			uid := 0
			arch := "amd64"
			switch kind {
			case "args":
				args = []string{"/bin/sh"}
			case "uid":
				uid = 1000
			case "arch":
				arch = "386"
			case "clock":
				system.clock = 6000
			case "nnp", "open", "before", "after":
				system.failure = kind
			case "get":
				system.deny = true
			case "project":
				system.before.project = 43
			case "readonly":
				system.before.mounts = mounts
			case "overflow":
				system.value.blockHard = 1 << 63
			case "fields":
				system.value.valid = 0
			case "drift":
				system.change = func() { system.after.inode++ }
			case "late":
				system.change = func() { system.clock = 6000 }
			}
			if _, err := readQuota(args, uid, 0, arch, []byte(quotaPacket), system); err == nil {
				t.Fatal("unsafe reading accepted")
			}
			for _, call := range system.calls {
				if call == "promote" {
					t.Fatal("readonly role mutated mount")
				}
			}
		})
	}
}

func TestQuotaReadonlyPhaseNeverPromotesAndRefusesWritableView(t *testing.T) {
	system := quotaFixture()
	system.before.mounts = mounts
	system.after.mounts = mounts
	raw, err := readReadonlyQuota(nil, 0, 0, "arm64", []byte(quotaPacket), system)
	if err != nil {
		t.Fatal(err)
	}
	var result quotaReceipt
	if json.Unmarshal(raw, &result) != nil || !result.InspectionOnly || result.Reading.HardBytes != "4096" {
		t.Fatalf("invalid readonly receipt: %s", raw)
	}
	if !reflect.DeepEqual(system.calls, []string{"nnp", "open", "before", "get-quota", "after", "close"}) {
		t.Fatal(system.calls)
	}
	if _, err = readQuota(nil, 0, 0, "amd64", []byte(quotaPacket), quotaFixture()); err != nil {
		t.Fatal(err)
	}
	if _, err = readReadonlyQuota(nil, 0, 0, "amd64", []byte(quotaPacket), quotaFixture()); err == nil {
		t.Fatal("readonly role accepted writable topology")
	}
}

func TestQuotaReadonlyPhaseAndLifetimeMustRemainUnchanged(t *testing.T) {
	for _, kind := range []string{"phase", "get", "late", "nonce"} {
		t.Run(kind, func(t *testing.T) {
			system := quotaFixture()
			system.before.mounts, system.after.mounts = mounts, mounts
			raw := quotaPacket
			switch kind {
			case "phase":
				system.after.mounts = strings.ReplaceAll(mounts, " ro,", " rw,")
			case "get":
				system.deny = true
			case "late":
				system.change = func() { system.clock = 6000 }
			case "nonce":
				raw = packet
			}
			if _, err := readReadonlyQuota(nil, 0, 0, "amd64", []byte(raw), system); err == nil {
				t.Fatal("invalid readonly quota read accepted")
			}
			for _, call := range system.calls {
				if call == "promote" {
					t.Fatal("quota reader attempted promotion")
				}
			}
		})
	}
}
