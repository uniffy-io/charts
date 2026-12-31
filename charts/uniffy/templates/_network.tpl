{{/* Rule to or from peers on one port. No peers means any address. */}}
{{- define "uniffy.network.rule" -}}
- ports:
    {{- range .ports }}
    - { protocol: TCP, port: {{ . }} }
    {{- end }}
  {{- with .peers }}
  {{ $.direction }}: {{- toYaml . | nindent 4 }}
  {{- end }}
{{- end }}

{{/* Peer for the pods of one component of this release. */}}
{{- define "uniffy.network.pods" -}}
podSelector:
  matchLabels: {{- include "uniffy.selectorLabels" . | nindent 4 }}
{{- end }}

{{- define "uniffy.network.dns" -}}
- ports:
    - { protocol: UDP, port: 53 }
    - { protocol: TCP, port: 53 }
  {{- with .Values.networkPolicy.dns.peers }}
  to: {{- toYaml . | nindent 4 }}
  {{- end }}
{{- end }}

{{/*
Rule to a store: the pod of this chart, or the peers of your own.
  root, component
  port      of the pod
  own       true if the chart runs it
  external  block under networkPolicy
  address   port in the address of your own
*/}}
{{- define "uniffy.network.store" -}}
{{- if .own -}}
{{- include "uniffy.network.rule" (dict "direction" "to" "peers" (list (include "uniffy.network.pods" . | fromYaml)) "ports" (list .port)) -}}
{{- else -}}
{{- include "uniffy.network.rule" (dict "direction" "to" "peers" .external.peers "ports" (list (default .address .external.port))) -}}
{{- end -}}
{{- end }}

{{- define "uniffy.network.postgres" -}}
{{- $v := .Values -}}
{{- include "uniffy.network.store" (dict "root" . "component" "postgres" "port" 5432 "own" $v.postgres.enabled "external" $v.networkPolicy.externalPostgres "address" $v.postgres.external.port) -}}
{{- end }}

{{- define "uniffy.network.storage" -}}
{{- $v := .Values -}}
{{- include "uniffy.network.store" (dict "root" . "component" "storage" "port" 9000 "own" $v.storage.enabled "external" $v.networkPolicy.externalStorage "address" (include "uniffy.urlPort" $v.storage.external.endpoint)) -}}
{{- end }}

{{- define "uniffy.network.search" -}}
{{- $v := .Values -}}
{{- include "uniffy.network.store" (dict "root" . "component" "search" "port" 7700 "own" $v.search.enabled "external" $v.networkPolicy.externalSearch "address" (include "uniffy.urlPort" $v.search.external.url)) -}}
{{- end }}

{{- define "uniffy.network.valkey" -}}
{{- $v := .Values -}}
{{- include "uniffy.network.store" (dict "root" . "component" "valkey" "port" 6379 "own" $v.valkey.enabled "external" $v.networkPolicy.externalValkey "address" $v.valkey.external.port) -}}
{{- end }}

{{- define "uniffy.network.livekit" -}}
{{- $v := .Values -}}
{{- include "uniffy.network.store" (dict "root" . "component" "livekit" "port" 7880 "own" $v.livekit.enabled "external" $v.networkPolicy.externalLivekit "address" (include "uniffy.urlPort" $v.livekit.external.url)) -}}
{{- end }}

{{/* Organizations may bring a mail server of their own, so any address is open on the mail ports. */}}
{{- define "uniffy.network.mail" -}}
{{- $ports := list 25 465 587 2525 -}}
{{- with .Values.config.UNIFFY_SMTP_PORT }}{{ $ports = append $ports (int .) | uniq }}{{ end -}}
{{- include "uniffy.network.rule" (dict "direction" "to" "ports" $ports) -}}
{{- end }}

{{/* The internet without private, link local and metadata addresses. */}}
{{- define "uniffy.network.internet" -}}
- ports:
    - { protocol: TCP, port: 1, endPort: 65535 }
  to:
    - ipBlock:
        cidr: 0.0.0.0/0
        except: [10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16]
    - ipBlock:
        cidr: ::/0
        except: ["::1/128", "fc00::/7", "fe80::/10"]
    {{- range splitList "," (default "" .Values.config.UNIFFY_OUTBOUND_ALLOWED_PRIVATE_NETWORKS) }}
    {{- with trim . }}
    - ipBlock:
        cidr: {{ . | quote }}
    {{- end }}
    {{- end }}
{{- end }}
