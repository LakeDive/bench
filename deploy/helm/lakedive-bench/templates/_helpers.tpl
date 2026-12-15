{{- define "lakedive.labels" -}}
app.kubernetes.io/name: lakedive-bench
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "lakedive.image" -}}
{{ .Values.image.repository }}:{{ .Values.image.tag | default (printf "v%s" .Chart.AppVersion) }}
{{- end }}

{{- define "lakedive.secret" -}}
{{ .Values.existingSecret | default .Release.Name }}
{{- end }}

{{- define "lakedive.hasCA" -}}
{{- if or .Values.caBundle.openshiftInject .Values.caBundle.existingConfigMap }}true{{ end }}
{{- end }}

{{/* Settings shared by the setup Job and the server. */}}
{{- define "lakedive.env" -}}
- name: GITLAB_URL
  value: {{ required "gitlab.url is required" .Values.gitlab.url | quote }}
- name: GITLAB_PROJECT
  value: {{ required "gitlab.project is required" .Values.gitlab.project | quote }}
- name: BENCH_SITE_URL
  value: {{ required "url is required" .Values.url | trimSuffix "/" | quote }}
- name: LAKEDIVE_IMAGE
  value: {{ include "lakedive.image" . | quote }}
- name: GITLAB_TOKEN
  valueFrom:
    secretKeyRef: {name: {{ include "lakedive.secret" . }}, key: GITLAB_TOKEN}
{{- range list "TRINO_PASSWORD" "OAUTH_CLIENT_ID" "OAUTH_CLIENT_SECRET" "TOKEN_SECRET" }}
- name: {{ . }}
  valueFrom:
    secretKeyRef: {name: {{ include "lakedive.secret" $ }}, key: {{ . }}, optional: true}
{{- end }}
{{- if include "lakedive.hasCA" . }}
- name: SSL_CERT_FILE
  value: {{ .Values.caBundle.mountPath | quote }}
- name: REQUESTS_CA_BUNDLE
  value: {{ .Values.caBundle.mountPath | quote }}
- name: GIT_SSL_CAINFO
  value: {{ .Values.caBundle.mountPath | quote }}
- name: NODE_EXTRA_CA_CERTS
  value: {{ .Values.caBundle.mountPath | quote }}
{{- end }}
{{- end }}

{{- define "lakedive.caMount" -}}
{{- if include "lakedive.hasCA" . }}
- name: trusted-ca
  mountPath: {{ .Values.caBundle.mountPath }}
  subPath: {{ ternary "ca-bundle.crt" .Values.caBundle.key .Values.caBundle.openshiftInject }}
  readOnly: true
{{- end }}
{{- end }}

{{- define "lakedive.caVolume" -}}
{{- if include "lakedive.hasCA" . }}
- name: trusted-ca
  configMap:
    name: {{ ternary (printf "%s-trusted-ca" .Release.Name) .Values.caBundle.existingConfigMap .Values.caBundle.openshiftInject }}
{{- end }}
{{- end }}
