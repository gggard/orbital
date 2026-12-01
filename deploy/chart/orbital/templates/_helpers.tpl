{{- define "orbital.fullname" -}}
{{- printf "%s" .Release.Name | trunc 50 | trimSuffix "-" -}}
{{- end -}}

{{- define "orbital.labels" -}}
app.kubernetes.io/name: orbital
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "orbital.controlPlaneName" -}}
{{ include "orbital.fullname" . }}-control-plane
{{- end -}}

{{- define "orbital.consoleName" -}}
{{ include "orbital.fullname" . }}-console
{{- end -}}

{{- define "orbital.pythonVersionsJson" -}}
{{- $d := dict -}}
{{- range .Values.baseImages.pythonVersions -}}
{{- $_ := set $d . (printf "streamlit-base:py%s" .) -}}
{{- end -}}
{{- $d | toJson -}}
{{- end -}}

{{- define "orbital.authSecretName" -}}
{{- if .Values.auth.console.existingSecret -}}
{{ .Values.auth.console.existingSecret }}
{{- else -}}
{{ include "orbital.fullname" . }}-auth
{{- end -}}
{{- end -}}

{{- define "orbital.secretsEncryptionSecretName" -}}
{{- if .Values.secrets.existingSecret -}}
{{ .Values.secrets.existingSecret }}
{{- else -}}
{{ include "orbital.fullname" . }}-secrets-encryption
{{- end -}}
{{- end -}}

{{- define "orbital.registryTlsSecretName" -}}
{{- if .Values.registry.tls.existingSecret -}}
{{ .Values.registry.tls.existingSecret }}
{{- else -}}
{{ include "orbital.fullname" . }}-registry-tls
{{- end -}}
{{- end -}}

{{- define "orbital.registryAuthEnabled" -}}
{{- if and .Values.registry.internal.enabled .Values.registry.internal.auth.enabled -}}true{{- end -}}
{{- end -}}

{{- define "orbital.registryAuthSecretName" -}}
{{ include "orbital.fullname" . }}-registry-auth
{{- end -}}

{{- define "orbital.registryServiceFQDN" -}}
{{ include "orbital.fullname" . }}-registry.{{ .Release.Namespace }}.svc.cluster.local
{{- end -}}

{{/*
After a base-image buildctl run with --metadata-file /tmp/metadata.json: the
digest it pushed, as the container's termination message. Builds use the
base image by that digest (src/orbital/k8s/digests.py).
*/}}
{{- define "orbital.reportDigest" -}}
digest=$(grep -o '"containerimage.digest": *"sha256:[0-9a-f]*"' /tmp/metadata.json | grep -o 'sha256:[0-9a-f]*' || true)
[ -n "$digest" ] || { echo "BuildKit reported no image digest"; exit 1; }
printf '%s' "$digest" > /dev/termination-log
echo "pushed $digest"
{{- end }}
