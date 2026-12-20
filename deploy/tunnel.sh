#!/bin/sh
# Runs only in the RADIUS container network namespace. No host routing changes.
set -eu
ip link del efir0 2>/dev/null || true
ip link add dev efir0 type wireguard
trap 'ip link del efir0; exit 0' TERM INT
ip addr add 10.245.91.1/24 dev efir0
wg setconf efir0 /run/tunnel/wg.conf
ip link set mtu 1380 dev efir0
rule() { chain=$1; shift; iptables -C "$chain" "$@" 2>/dev/null || iptables -I "$chain" 1 "$@"; }
rule FORWARD -i efir0 -j DROP
rule FORWARD -o efir0 -j DROP
# Only the owner's device can reach this router, on its two management ports.
rule FORWARD -i efir0 -o efir0 -s 10.245.91.254/32 -d 10.245.91.2/32 -p tcp -m multiport --dports 22,8291 -m conntrack --ctstate NEW,ESTABLISHED -j ACCEPT
rule FORWARD -i efir0 -o efir0 -s 10.245.91.2/32 -d 10.245.91.254/32 -p tcp -m multiport --sports 22,8291 -m conntrack --ctstate ESTABLISHED -j ACCEPT
rule INPUT -i efir0 -j DROP
rule INPUT -i efir0 -s 10.245.91.2 -d 10.245.91.1 -p icmp --icmp-type echo-request -j ACCEPT
rule INPUT -i efir0 -s 10.245.91.2 -d 10.245.91.1 -p udp -m multiport --dports 1812,1813 -j ACCEPT
rule INPUT -i efir0 -s 10.245.91.2 -d 10.245.91.1 -p tcp --dport 443 -j ACCEPT
rule INPUT -i efir0 -s 10.245.91.2 -d 10.245.91.1 -p tcp --sport 8728 -m conntrack --ctstate ESTABLISHED -j ACCEPT
for dst in 10.245.91.0/25 10.245.91.128/26 10.245.91.192/27 10.245.91.224/28 10.245.91.240/29 10.245.91.248/30 10.245.91.252/31; do
  rule INPUT -i efir0 -s "$dst" -d 10.245.91.1 -p udp -m multiport --dports 1812,1813 -j ACCEPT
  rule INPUT -i efir0 -s "$dst" -d 10.245.91.1 -p tcp --dport 443 -j ACCEPT
  rule INPUT -i efir0 -s "$dst" -d 10.245.91.1 -p tcp --sport 8728 -m conntrack --ctstate ESTABLISHED -j ACCEPT
done
ip link set efir0 up
if [ -f /run/tunnel/bridge.key ]; then exec python /app/deploy/peers.py; fi
while :; do sleep 3600 & wait $!; done
