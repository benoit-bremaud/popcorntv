#!/bin/sh
# Fixed public observations only. NUL separates frames; failures return no proof.
set -eu
wg show tun0 public-key
printf '\000'
wg show tun0 endpoints
printf '\000'
wg show tun0 allowed-ips
printf '\000'
wg show tun0 latest-handshakes
printf '\000'
wg show tun0 fwmark
printf '\000'
iptables --version
printf '\000'
ip6tables --version
printf '\000'
iptables-save
printf '\000'
ip6tables-save
printf '\000'
ip -4 route show table all
printf '\000'
ip -4 rule show
printf '\000'
ip -6 route show table all
printf '\000'
ip -6 rule show
printf '\000'
cat /proc/sys/net/ipv6/conf/all/disable_ipv6
printf '\000'
cat /etc/resolv.conf
printf '\000'
readlink /proc/self/ns/net
printf '\000'
