{{- define "terraria.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- define "terraria.fullname" -}}
{{- default (printf "%s-%s" .Release.Name (include "terraria.name" .)) .Values.fullnameOverride | trunc 54 | trimSuffix "-" -}}
{{- end -}}
{{- define "terraria.labels" -}}
app.kubernetes.io/name: {{ include "terraria.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | quote }}
{{- end -}}
{{- define "terraria.release" -}}
{{- $found := dict -}}
{{- range (.Files.Get "files/releases.json" | fromJson).releases -}}
{{- if and (eq .flavor $.Values.flavor) (eq .version $.Values.version) -}}
{{- $found = . -}}
{{- end -}}
{{- end -}}
{{- if not $found -}}{{ fail (printf "Unsupported %s version %s; select an entry from files/releases.json" .Values.flavor .Values.version) }}{{- end -}}
{{- $found | toJson -}}
{{- end -}}
{{- define "terraria.image" -}}
{{- $release := include "terraria.release" . | fromJson -}}
{{- if .Values.image.digest -}}
{{ printf "%s@%s" .Values.image.repository .Values.image.digest }}
{{- else -}}
{{ printf "%s:%s-%s-r%v" .Values.image.repository .Values.flavor .Values.version $release.imageRevision }}
{{- end -}}
{{- end -}}
{{- define "terraria.dbSecret" -}}
{{- if eq .Values.database.mode "bundled" -}}{{ .Values.mariadb.auth.existingSecret }}{{- else -}}{{ .Values.database.external.existingSecret }}{{- end -}}
{{- end -}}
{{- define "terraria.dbPasswordKey" -}}
{{- if eq .Values.database.mode "bundled" -}}{{ .Values.mariadb.auth.secretKeys.userPasswordKey }}{{- else -}}{{ .Values.database.external.passwordKey }}{{- end -}}
{{- end -}}
{{- define "terraria.settings" -}}
{{- $release := include "terraria.release" . | fromJson -}}
{{- $settings := dict "flavor" .Values.flavor "version" .Values.version "profile" $release.configProfile "world" .Values.world "server" .Values.server "config" .Values.config "database" .Values.database -}}
{{- if eq .Values.database.mode "bundled" -}}
{{- $_ := set $settings "database" (dict "mode" "bundled" "external" (dict "host" (include "mariadb.fullname" .Subcharts.mariadb) "port" .Values.mariadb.service.port "name" .Values.mariadb.auth.database "username" .Values.mariadb.auth.username)) -}}
{{- end -}}
{{- $settings | toJson -}}
{{- end -}}
