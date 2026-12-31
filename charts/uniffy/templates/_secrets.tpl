{{/*
Content of a Secret this chart generates, encoded. Values in the cluster are kept.
New ones are remembered for the rest of this render, so that every template sees
the same.
  root
  block  values block the Secret belongs to
  name   of the Secret
  keys   list of names
  digits  true writes 64 digits instead of 48 letters and digits
*/}}
{{- define "uniffy.generate" -}}
{{- if not (hasKey .block "generated") -}}
{{- $live := default dict (lookup "v1" "Secret" .root.Release.Namespace .name).data -}}
{{- $data := dict -}}
{{- range .keys -}}
{{- $_ := set $data . (default (ternary (randNumeric 64) (randAlphaNum 48) (default false $.digits) | b64enc) (index $live .)) -}}
{{- end -}}
{{- $_ := set .block "generated" $data -}}
{{- end -}}
{{- toYaml .block.generated -}}
{{- end }}

{{/* Secret with the Valkey passwords of the app. */}}
{{- define "uniffy.valkey.secret" -}}
{{- if .Values.valkey.enabled -}}
{{- default (printf "%s-valkey" (include "uniffy.fullname" .)) .Values.valkey.existingSecret -}}
{{- else -}}
{{- .Values.existingSecret -}}
{{- end -}}
{{- end }}

{{/* Its content, or empty if the chart generates none. */}}
{{- define "uniffy.valkey.generated" -}}
{{- if and .Values.valkey.enabled (not .Values.valkey.existingSecret) -}}
{{- $keys := list -}}
{{- range (include "uniffy.access" . | fromYaml).processes -}}
{{- if has "valkey" .stores }}{{ $keys = append $keys (printf "UNIFFY_VALKEY_PASSWORD_%s" .suffix) }}{{ end -}}
{{- end -}}
{{- include "uniffy.generate" (dict "root" . "block" .Values.valkey "name" (include "uniffy.valkey.secret" .) "keys" $keys) -}}
{{- end -}}
{{- end }}

{{/* Secret with the PostgreSQL passwords. */}}
{{- define "uniffy.postgres.secret" -}}
{{- if .Values.postgres.enabled -}}
{{- default (printf "%s-postgres" (include "uniffy.fullname" .)) .Values.postgres.existingSecret -}}
{{- else -}}
{{- .Values.existingSecret -}}
{{- end -}}
{{- end }}

{{/* Its content, or empty if the chart generates none. */}}
{{- define "uniffy.postgres.generated" -}}
{{- if and .Values.postgres.enabled (not .Values.postgres.existingSecret) -}}
{{- $keys := list "UNIFFY_POSTGRES_MIGRATION_PASSWORD" -}}
{{- range (include "uniffy.access" . | fromYaml).processes -}}
{{- if has "postgres" .stores }}{{ $keys = append $keys (printf "UNIFFY_POSTGRES_PASSWORD_%s" .suffix) }}{{ end -}}
{{- end -}}
{{- include "uniffy.generate" (dict "root" . "block" .Values.postgres "name" (include "uniffy.postgres.secret" .) "keys" $keys) -}}
{{- end -}}
{{- end }}

{{/* Secret with the logins for object storage. */}}
{{- define "uniffy.storage.secret" -}}
{{- if .Values.storage.enabled -}}
{{- default (printf "%s-storage" (include "uniffy.fullname" .)) .Values.storage.existingSecret -}}
{{- else -}}
{{- .Values.existingSecret -}}
{{- end -}}
{{- end }}

{{/* Its content, or empty if the chart generates none. */}}
{{- define "uniffy.storage.generated" -}}
{{- if and .Values.storage.enabled (not .Values.storage.existingSecret) -}}
{{- $keys := list -}}
{{- range (include "uniffy.access" . | fromYaml).processes -}}
{{- if has "storage" .stores }}{{ $keys = append $keys (printf "UNIFFY_S3_SECRET_KEY_%s" .suffix) }}{{ end -}}
{{- end -}}
{{- include "uniffy.generate" (dict "root" . "block" .Values.storage "name" (include "uniffy.storage.secret" .) "keys" $keys) -}}
{{- end -}}
{{- end }}

{{/* Secret with the two keys for Meilisearch. */}}
{{- define "uniffy.search.secret" -}}
{{- if .Values.search.enabled -}}
{{- default (printf "%s-search" (include "uniffy.fullname" .)) .Values.search.existingSecret -}}
{{- else -}}
{{- .Values.existingSecret -}}
{{- end -}}
{{- end }}

{{/* Its content, or empty if the chart generates none. */}}
{{- define "uniffy.search.generated" -}}
{{- if and .Values.search.enabled (not .Values.search.existingSecret) -}}
{{- $data := include "uniffy.generate" (dict "root" . "block" .Values.search "name" (include "uniffy.search.secret" .) "keys" (list "UNIFFY_MEILISEARCH_MASTER_KEY") "digits" true) | fromYaml -}}
{{- $_ := set $data "UNIFFY_MEILISEARCH_API_KEY" (include "uniffy.search.apiKey" (dict "id" (include "uniffy.search.keyId" .) "masterKey" ($data.UNIFFY_MEILISEARCH_MASTER_KEY | b64dec)) | b64enc) -}}
{{- toYaml $data -}}
{{- end -}}
{{- end }}

{{- define "uniffy.search.keyId" -}}
6b1f5c1e-7f0a-4d5c-9a53-0c6f3b8f2a11
{{- end }}

{{/*
Meilisearch does not let anybody choose a key. It is always the HMAC-SHA256 of its id
under the master key, so the chart can know it before Meilisearch runs. Helm has no
HMAC. A master key of 64 digits fills exactly one block, and the two lists hold each
digit combined with the inner and the outer pad.
*/}}
{{- define "uniffy.search.apiKey" -}}
{{- if not (regexMatch "^[0-9]{64}$" .masterKey) }}{{ fail "UNIFFY_MEILISEARCH_MASTER_KEY in the generated Secret must have 64 digits. Restore it, or delete the Secret to get a new one." }}{{ end -}}
{{- $inner := list "06" "07" "04" "05" "02" "03" "00" "01" "0e" "0f" -}}
{{- $outer := list "6c" "6d" "6e" "6f" "68" "69" "6a" "6b" "64" "65" -}}
{{- $innerHex := "" -}}
{{- $outerHex := "" -}}
{{- range splitList "" .masterKey -}}
{{- $innerHex = print $innerHex (index $inner (atoi .)) -}}
{{- $outerHex = print $outerHex (index $outer (atoi .)) -}}
{{- end -}}
{{- $digest := sha256sum (print (include "uniffy.unhex" $innerHex) .id) -}}
{{- sha256sum (include "uniffy.unhex" (print $outerHex $digest)) -}}
{{- end }}

{{/* Bytes of a hexadecimal text. The path of an address is the one place where Helm decodes them. */}}
{{- define "uniffy.unhex" -}}
{{- (urlParse (print "x://x/" (regexReplaceAll "(..)" . "%${1}"))).path | trimPrefix "/" -}}
{{- end }}

{{/* Secret with the LiveKit key and the password of its Valkey user. */}}
{{- define "uniffy.livekit.secret" -}}
{{- if .Values.livekit.enabled -}}
{{- default (printf "%s-livekit" (include "uniffy.fullname" .)) .Values.livekit.existingSecret -}}
{{- else -}}
{{- .Values.existingSecret -}}
{{- end -}}
{{- end }}

{{/* Its content, or empty if the chart generates none. */}}
{{- define "uniffy.livekit.generated" -}}
{{- if and (include "uniffy.livekit.enabled" .) (not .Values.livekit.existingSecret) -}}
{{- include "uniffy.generate" (dict "root" . "block" .Values.livekit "name" (include "uniffy.livekit.secret" .) "keys" (list "UNIFFY_LIVEKIT_API_SECRET" "UNIFFY_LIVEKIT_VALKEY_PASSWORD")) -}}
{{- end -}}
{{- end }}

{{/*
Annotations that restart every user of a generated Secret at once when it changes.
  root
  secrets  any of postgres, valkey, storage, search and livekit
*/}}
{{- define "uniffy.secretChecksums" -}}
{{- $root := .root -}}
{{- $checksums := dict -}}
{{- range $secret := .secrets -}}
{{- with include (printf "uniffy.%s.generated" $secret) $root -}}
{{- $_ := set $checksums (printf "checksum/%s-secret" $secret) (sha256sum .) -}}
{{- end -}}
{{- end -}}
{{- toYaml $checksums -}}
{{- end }}
