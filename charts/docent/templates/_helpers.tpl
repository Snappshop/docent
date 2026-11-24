{{- define "docent.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- define "docent.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "docent.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | quote }}
{{ include "docent.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- with .Values.cluster }}
cluster: {{ . | quote }}
{{- end }}
{{- end -}}

{{- define "docent.selectorLabels" -}}
app.kubernetes.io/name: {{ include "docent.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "docent.mcp.fullname" -}}
{{- printf "%s-mcp" (include "docent.fullname" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "docent.access" -}}
{{- toJson (merge (dict "@scheduler" .Values.access.scheduled) .Values.access.users) -}}
{{- end -}}

{{- define "docent.mcp.url" -}}
{{- printf "http://%s.%s.svc.cluster.local:8765/mcp" (include "docent.mcp.fullname" .) .Release.Namespace -}}
{{- end -}}

{{- define "docent.scheduleEnv" -}}
- name: DOCENT_PLATFORM
  value: {{ .Values.chat.platform | quote }}
- name: DOCENT_TIMEZONE
  value: {{ .Values.schedule.timezone | quote }}
- name: DOCENT_WORKDAYS
  value: {{ join "," .Values.schedule.workdays | quote }}
- name: DOCENT_WORK_START_HOUR
  value: {{ .Values.schedule.workStartHour | quote }}
- name: DOCENT_WORK_END_HOUR
  value: {{ .Values.schedule.workEndHour | quote }}
{{- end -}}

{{/* The secret env name holding the bot token of chat.platform. */}}
{{- define "docent.chatToken" -}}
{{- $names := dict "mattermost" "MATTERMOST_TOKEN" "telegram" "TELEGRAM_BOT_TOKEN" "bale" "BALE_BOT_TOKEN" -}}
{{- get $names .Values.chat.platform | required "chat.platform must be mattermost, telegram or bale" -}}
{{- end -}}

{{/* Non-secret settings of chat.platform (the agent and the notifier). */}}
{{- define "docent.chatEnv" -}}
{{- if eq .Values.chat.platform "mattermost" }}
- name: MATTERMOST_URL
  value: {{ .Values.mattermost.url | quote }}
{{- else if and (eq .Values.chat.platform "telegram") .Values.telegram.apiUrl }}
- name: TELEGRAM_API_URL
  value: {{ .Values.telegram.apiUrl | quote }}
{{- else if and (eq .Values.chat.platform "bale") .Values.bale.apiUrl }}
- name: BALE_API_URL
  value: {{ .Values.bale.apiUrl | quote }}
{{- end }}
{{- end -}}

{{/*
Container env from .Values.env (your secrets file), only the given names, each required.
Each entry is {value: ...} (or a plain string, or any EnvVar source such as valueFrom).
Usage: include "docent.env" (list . (list "A" "B"))
*/}}
{{- define "docent.env" -}}
{{- $root := index . 0 -}}
{{- range $name := index . 1 }}
{{- $item := index ($root.Values.env | default dict) $name }}
{{- if kindIs "string" $item }}{{ $item = dict "value" $item }}{{ end }}
{{- if not (or (dig "value" "" ($item | default dict)) (dig "valueFrom" "" ($item | default dict))) }}
{{- fail (printf "env.%s is required (set it in your secrets values file)" $name) }}
{{- end }}
- name: {{ $name }}
  {{- toYaml $item | nindent 2 }}
{{- end }}
{{- end }}
