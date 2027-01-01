{{/* Rules the schema cannot express. Every message names the value to change. */}}
{{- define "uniffy.validate" -}}
{{- $v := .Values -}}
{{- $access := include "uniffy.access" . | fromYaml -}}
{{- if not (or $v.hostname $v.publicUrl) }}{{ fail "Set hostname to the public name of the app." }}{{ end -}}
{{- if and $v.postgres.enabled $v.postgres.external.host }}{{ fail "Set postgres.external.host or postgres.enabled, not both." }}{{ end -}}
{{- if not (or $v.postgres.enabled $v.postgres.external.host) }}{{ fail "Set postgres.external.host to your server, or postgres.enabled=true to run a small one." }}{{ end -}}
{{- range list "config_file" "data_directory" "hba_file" "ident_file" "listen_addresses" "port" "unix_socket_directories" -}}
{{- if hasKey $v.postgres.config . }}{{ fail (printf "postgres.config.%s is set by the chart. Remove it." .) }}{{ end -}}
{{- end -}}
{{- if and $v.storage.enabled $v.storage.external.endpoint }}{{ fail "Set storage.external.endpoint or storage.enabled, not both." }}{{ end -}}
{{- if not (or $v.storage.enabled $v.storage.external.endpoint) }}{{ fail "Set storage.external.endpoint to your object storage, or storage.enabled=true to run a small one." }}{{ end -}}
{{- if and $v.search.enabled $v.search.external.url }}{{ fail "Set search.external.url or search.enabled, not both." }}{{ end -}}
{{- if not (or $v.search.enabled $v.search.external.url) }}{{ fail "Set search.external.url to your Meilisearch, or search.enabled=true to run a small one." }}{{ end -}}
{{- range $store, $owned := dict "storage" (list "RUSTFS_VOLUMES" "RUSTFS_REGION" "RUSTFS_ADDRESS" "RUSTFS_ACCESS_KEY" "RUSTFS_ACCESS_KEY_FILE" "RUSTFS_SECRET_KEY" "RUSTFS_SECRET_KEY_FILE" "RUSTFS_ROOT_USER" "RUSTFS_ROOT_PASSWORD" "RUSTFS_CHECK_UPDATES" "RUSTFS_CONSOLE_ENABLE" "RUSTFS_OBS_LOG_DIRECTORY") "search" (list "MEILI_HTTP_ADDR" "MEILI_DB_PATH" "MEILI_ENV" "MEILI_MASTER_KEY" "MEILI_NO_ANALYTICS" "MEILI_UPGRADE_DB") -}}
{{- range $owned -}}
{{- if hasKey (index $v $store).config . }}{{ fail (printf "%s.config.%s is set by the chart. Remove it." $store .) }}{{ end -}}
{{- end -}}
{{- end -}}
{{- if and (not $v.valkey.enabled) (not $v.valkey.external.host) }}{{ fail "Set valkey.external.host, or keep valkey.enabled." }}{{ end -}}
{{- if hasPrefix "allkeys-" (toString (index $v.valkey.config "maxmemory-policy")) }}{{ fail "valkey.config.maxmemory-policy must not be an allkeys policy. It would delete live edits that are not saved yet." }}{{ end -}}
{{- range list "aclfile" "requirepass" "user" "port" "dir" "bind" "protected-mode" -}}
{{- if hasKey $v.valkey.config . }}{{ fail (printf "valkey.config.%s is set by the chart. Remove it." .) }}{{ end -}}
{{- end -}}
{{- if and $v.gateway.enabled (not $v.gateway.parentRef.name) }}{{ fail "Set gateway.parentRef.name to your Gateway, or gateway.enabled=false to bring your own routes." }}{{ end -}}
{{- if and $v.gateway.enabled (not $v.hostname) }}{{ fail "Set hostname. The routes need it." }}{{ end -}}
{{- if and $v.operatorApi.allowedCIDRs (not $v.gateway.enabled) }}{{ fail "operatorApi.allowedCIDRs works on the routes of this chart and needs gateway.enabled." }}{{ end -}}
{{- if $v.calls.enabled -}}
{{- if $v.livekit.enabled -}}
{{- include "uniffy.validate.livekit" . -}}
{{- else -}}
{{- $external := $v.livekit.external -}}
{{- if not $external.url }}{{ fail "Set livekit.external.url to your LiveKit server, or keep livekit.enabled." }}{{ end -}}
{{- if not $external.apiKey }}{{ fail "Set livekit.external.apiKey to the key name your LiveKit server knows." }}{{ end -}}
{{- if and $v.gateway.enabled (hasPrefix "/" $v.calls.publicUrl) (not $external.service.name) }}{{ fail "Set livekit.external.service.name, so that calls.publicUrl can be routed. A LiveKit server outside the cluster takes a full wss address in calls.publicUrl." }}{{ end -}}
{{- end -}}
{{- end -}}
{{- $settings := dict "config" $v.config -}}
{{- range list "backend" "workerCore" "workerEgress" "workerMedia" "migrate" -}}
{{- $_ := set $settings (printf "%s.env" .) (index $v .).env -}}
{{- end -}}
{{- range $where, $values := $settings -}}
{{- range $name, $_ := $values -}}
{{- if has $name $access.chartOwned }}{{ fail (printf "%s.%s is set by the chart. Use the value it belongs to and remove it here." $where $name) }}{{ end -}}
{{- if has $name $access.secretKeys }}{{ fail (printf "%s.%s is a credential. Put it in the Secret %s." $where $name $v.existingSecret) }}{{ end -}}
{{- end -}}
{{- end -}}
{{- range $name, $_ := $v.config -}}
{{- if not (or (hasPrefix "UNIFFY_" $name) (has (upper $name) $access.libraryNames)) }}{{ fail (printf "config.%s is no setting of Uniffy. Their names start with UNIFFY_. Put variables of other software under env of a workload." $name) }}{{ end -}}
{{- end -}}
{{- range $source := $v.configSecrets -}}
{{- range $source.keys -}}
{{- if or (has . $access.chartOwned) (has . $access.secretKeys) }}{{ fail (printf "configSecrets: %s is already handled by the chart. Put credentials in the Secret %s." . $v.existingSecret) }}{{ end -}}
{{- end -}}
{{- end -}}
{{- end }}

{{- define "uniffy.validate.livekit" -}}
{{- $v := .Values -}}
{{- $livekit := $v.livekit -}}
{{- $mode := include "uniffy.livekit.mode" . -}}
{{- $media := $v.calls.media -}}
{{- $tls := $v.calls.tls -}}
{{- if and $v.calls.turn.urls (or $media.externalIP $v.calls.hostname $tls.hostname) }}{{ fail "calls.turn.urls replaces calls.hostname, calls.media.externalIP and calls.tls. Set only one way for browsers to reach calls." }}{{ end -}}
{{- if and $media.externalIP $v.calls.hostname }}{{ fail "Set calls.hostname or calls.media.externalIP, not both." }}{{ end -}}
{{- if and (eq $mode "relay") (not (include "uniffy.livekit.hostname" .)) }}{{ fail "Set calls.hostname to the name under which browsers reach calls." }}{{ end -}}
{{- if and $tls.hostname (eq $tls.hostname $v.hostname) }}{{ fail "calls.tls.hostname must differ from hostname. The Gateway tells the two apart by name." }}{{ end -}}
{{- if and $tls.hostname $v.gateway.enabled (not $tls.sectionName) }}{{ fail "Set calls.tls.sectionName to the TLS listener for calls.tls.hostname on your Gateway." }}{{ end -}}
{{- if ne $mode "external" -}}
{{- $private := regexMatch "^(10|127|169\\.254|192\\.168|172\\.(1[6-9]|2[0-9]|3[01])|100\\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7]))\\." $media.externalIP -}}
{{- range $name, $port := dict "udpPort" $media.udpPort "tcpPort" $media.tcpPort -}}
{{- if and $port (lt (int $port) 1024) (or $private (not (has (int $port) (list 80 443)))) }}{{ fail (printf "Browsers refuse calls.media.%s=%v%s. Below 1024 they accept only 443 and 80, and not on a private calls.media.externalIP. Use a higher port, such as 7882." $name $port (ternary (printf " on %s" $media.externalIP) "" (ne $media.externalIP ""))) }}{{ end -}}
{{- end -}}
{{- end -}}
{{- if and (not (include "uniffy.livekit.manyPods" .)) (or (kindIs "invalid" $livekit.replicas) (gt (int $livekit.replicas) 1)) -}}
{{- if eq $mode "direct" }}{{ fail "calls.media.externalIP works with livekit.replicas=1 only. Use calls.hostname for more." }}{{ end -}}
{{- fail "More than one LiveKit replica needs livekit.podCIDRs, the pod network of your cluster, as in 10.42.0.0/16." -}}
{{- end -}}
{{- if and (not $v.valkey.enabled) (eq (int $v.valkey.external.database) (int $v.valkey.external.livekitDatabase)) }}{{ fail "valkey.external.livekitDatabase must differ from valkey.external.database." }}{{ end -}}
{{- range list "port" "keys" "key_file" "redis" "webhook" "prometheus" "prometheus_port" "turn" -}}
{{- if hasKey $livekit.config . }}{{ fail (printf "livekit.config.%s is set by the chart. Remove it." .) }}{{ end -}}
{{- end -}}
{{- range list "udp_port" "tcp_port" "node_ip" "use_external_ip" "stun_servers" "port_range_start" "port_range_end" -}}
{{- if hasKey (default dict $livekit.config.rtc) . }}{{ fail (printf "livekit.config.rtc.%s is set by the chart. Remove it." .) }}{{ end -}}
{{- end -}}
{{- end }}
