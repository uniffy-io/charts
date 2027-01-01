{{/* "true" while the chart runs LiveKit itself. */}}
{{- define "uniffy.livekit.enabled" -}}
{{- if and .Values.calls.enabled .Values.livekit.enabled }}true{{ end -}}
{{- end }}

{{/*
How browsers reach the LiveKit of this chart.
  relay     through the TURN server inside LiveKit, by name
  direct    straight to calls.media.externalIP
  external  through a TURN server outside this chart
*/}}
{{- define "uniffy.livekit.mode" -}}
{{- if include "uniffy.livekit.enabled" . -}}
{{- if .Values.calls.turn.urls }}external{{ else if .Values.calls.media.externalIP }}direct{{ else }}relay{{ end -}}
{{- end -}}
{{- end }}

{{/* "true" while LiveKit also takes audio and video over TLS, for networks without UDP. */}}
{{- define "uniffy.livekit.tls" -}}
{{- if and (has (include "uniffy.livekit.mode" .) (list "relay" "direct")) .Values.calls.tls.hostname }}true{{ end -}}
{{- end }}

{{/* "true" while the TURN server inside LiveKit listens on TCP. */}}
{{- define "uniffy.livekit.turnTcp" -}}
{{- if or (include "uniffy.livekit.tls" .) (and (eq (include "uniffy.livekit.mode" .) "relay") .Values.calls.media.tcpPort) }}true{{ end -}}
{{- end }}

{{/* "true" while a second LiveKit pod can serve calls next to the first. */}}
{{- define "uniffy.livekit.manyPods" -}}
{{- $mode := include "uniffy.livekit.mode" . -}}
{{- if or (eq $mode "external") (and (eq $mode "relay") .Values.livekit.podCIDRs) }}true{{ end -}}
{{- end }}

{{- define "uniffy.livekit.hostname" -}}
{{- default .Values.hostname .Values.calls.hostname -}}
{{- end }}

{{/* Addresses of the relay for browsers. The API adds a login. Empty unless browsers use it by name. */}}
{{- define "uniffy.livekit.turnUrls" -}}
{{- if eq (include "uniffy.livekit.mode" .) "relay" -}}
{{- $media := .Values.calls.media -}}
{{- $host := include "uniffy.livekit.hostname" . -}}
{{- $urls := list (printf "turn:%s:%v?transport=udp" $host $media.udpPort) -}}
{{- with $media.tcpPort }}{{ $urls = append $urls (printf "turn:%s:%v?transport=tcp" $host .) }}{{ end -}}
{{- with .Values.calls.tls.hostname }}{{ $urls = append $urls (printf "turns:%s:443?transport=tcp" .) }}{{ end -}}
{{- join "," $urls -}}
{{- end -}}
{{- end }}

{{/* Name of the key. It is no secret, and LiveKit signs its webhooks with it. */}}
{{- define "uniffy.livekit.apiKey" -}}
{{- ternary "uniffy" .Values.livekit.external.apiKey .Values.livekit.enabled -}}
{{- end }}

{{- define "uniffy.livekit.url" -}}
{{- if .Values.livekit.enabled -}}
{{- printf "http://%s-livekit:7880" (include "uniffy.fullname" .) -}}
{{- else -}}
{{- .Values.livekit.external.url -}}
{{- end -}}
{{- end }}

{{/* Content of livekit.yaml. It goes into an environment variable, because only there Kubernetes fills in the address of the pod. */}}
{{- define "uniffy.livekit.config" -}}
{{- $media := .Values.calls.media -}}
{{- $mode := include "uniffy.livekit.mode" . -}}
{{- $name := include "uniffy.fullname" . -}}
{{- /* Browsers refuse ports below 1024 on private addresses, and a pod has one. */ -}}
{{- $rtc := dict "udp_port" 7882 "tcp_port" 0 "use_external_ip" false -}}
{{- $own := dict
  "port" 7880
  "prometheus" (dict "port" 6789)
  "rtc" $rtc
  "redis" (dict "address" (printf "%s-valkey:6379" $name) "db" 1 "username" "livekit")
  "webhook" (dict "api_key" (include "uniffy.livekit.apiKey" .) "urls" (list (printf "http://%s-backend/internal/webhooks/livekit" $name)))
-}}
{{- if not .Values.valkey.enabled -}}
{{- $external := .Values.valkey.external -}}
{{- $_ := set $own "redis" (dict "address" (printf "%s:%v" $external.host $external.port) "db" $external.livekitDatabase "username" (ternary "livekit" $external.username (eq $external.credentials "separate"))) -}}
{{- end -}}
{{- $turn := dict "enabled" true -}}
{{- if include "uniffy.livekit.turnTcp" . -}}
{{- /* The Gateway ends TLS. LiveKit asks for a domain even when it sees none. UDP and TCP share a number, because load balancers such as the one of AWS send both to one port of the pod. */ -}}
{{- $_ := merge $turn (dict "domain" (default (include "uniffy.livekit.hostname" .) .Values.calls.tls.hostname) "tls_port" 3478 "external_tls" true) -}}
{{- end -}}
{{- if eq $mode "relay" -}}
{{- /* A relay to private addresses is refused by default. One pod needs only its own. */ -}}
{{- $_ := merge $turn (dict "udp_port" 3478 "allow_restricted_peer_cidrs" (default (list "POD_IP/32") .Values.livekit.podCIDRs)) -}}
{{- $_ := set $own "turn" $turn -}}
{{- else if eq $mode "direct" -}}
{{- $_ := set $rtc "udp_port" $media.udpPort -}}
{{- $_ := set $rtc "tcp_port" (default 0 $media.tcpPort) -}}
{{- /* Browsers need no STUN server to reach a fixed address. Without one in the list LiveKit names servers of Google and Twilio. */ -}}
{{- /* Nothing answers on this port. It must not be the media port, because Chromium drops all media from an address that it knows as a STUN server. */ -}}
{{- $_ := set $rtc "stun_servers" (list (printf "%s:%d" $media.externalIP (ternary 3479 3478 (eq (int $media.udpPort) 3478)))) -}}
{{- if include "uniffy.livekit.tls" . -}}
{{- $_ := set $own "turn" (set $turn "allow_restricted_peer_cidrs" (list (printf "%s/32" $media.externalIP))) -}}
{{- end -}}
{{- end -}}
{{- toYaml (merge $own .Values.livekit.config (dict "logging" (dict "json" true))) | replace "$(" "$$(" | replace "POD_IP/32" "$(NODE_IP)/32" -}}
{{- end }}

{{/*
Ports for audio and video, as a list of name, protocol, port and target.
  port    on the Service
  target  in the pod
*/}}
{{- define "uniffy.livekit.mediaPorts" -}}
{{- $media := .Values.calls.media -}}
{{- $mode := include "uniffy.livekit.mode" . -}}
{{- $ports := list -}}
{{- if eq $mode "external" -}}
{{- $ports = list (dict "name" "media-udp" "protocol" "UDP" "port" 7882 "target" 7882) -}}
{{- else if $mode -}}
{{- $relay := eq $mode "relay" -}}
{{- $ports = list (dict "name" "media-udp" "protocol" "UDP" "port" $media.udpPort "target" (ternary 3478 $media.udpPort $relay)) -}}
{{- with $media.tcpPort }}{{ $ports = append $ports (dict "name" "media-tcp" "protocol" "TCP" "port" . "target" (ternary 3478 . $relay)) }}{{ end -}}
{{- end -}}
{{- toYaml $ports -}}
{{- end }}

{{/* Where the password of the Valkey user of LiveKit is. An external Valkey keeps it with its other passwords. */}}
{{- define "uniffy.livekit.valkeyPassword" -}}
{{- $shared := and (not .Values.valkey.enabled) (eq .Values.valkey.external.credentials "shared") -}}
name: {{ ternary (include "uniffy.livekit.secret" .) .Values.existingSecret .Values.valkey.enabled }}
key: {{ ternary "UNIFFY_VALKEY_PASSWORD" "UNIFFY_LIVEKIT_VALKEY_PASSWORD" $shared }}
{{- end }}
