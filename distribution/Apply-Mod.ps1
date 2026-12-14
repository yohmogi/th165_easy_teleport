[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string] $OriginalGame,
    [string] $Key = 'C',
    [ValidateSet('Separate', 'Shared')]
    [string] $SaveMode
)

$ErrorActionPreference = 'Stop'

function Get-Sha256([byte[]] $Data) {
    $hasher = [System.Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($hasher.ComputeHash($Data)).Replace('-', '').ToLowerInvariant()
    } finally {
        $hasher.Dispose()
    }
}

function Convert-HexToBytes([string] $Hex) {
    if ($Hex -cnotmatch '\A(?:[0-9a-f]{2})+\z') {
        throw 'パッチデータに不正なバイト列があります。'
    }
    $bytes = [byte[]]::new($Hex.Length / 2)
    for ($index = 0; $index -lt $bytes.Length; $index++) {
        $bytes[$index] = [Convert]::ToByte($Hex.Substring($index * 2, 2), 16)
    }
    return ,$bytes
}

try {
    if (-not $OriginalGame) {
        $besideScript = Join-Path $PSScriptRoot 'th165.exe'
        if ([IO.File]::Exists($besideScript)) {
            $OriginalGame = $besideScript
        } else {
            Add-Type -AssemblyName System.Windows.Forms
            $picker = [System.Windows.Forms.OpenFileDialog]::new()
            try {
                $picker.Title = '秘封ナイトメアダイアリーの th165.exe を選択'
                $picker.Filter = '秘封ナイトメアダイアリー (th165.exe)|th165.exe'
                if ($picker.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
                    return
                }
                $OriginalGame = $picker.FileName
            } finally {
                $picker.Dispose()
            }
        }
    }
    if (Test-Path -LiteralPath $OriginalGame -PathType Container) {
        $OriginalGame = Join-Path $OriginalGame 'th165.exe'
    }
    $source = (Get-Item -LiteralPath $OriginalGame).FullName
    if ([IO.Path]::GetFileName($source) -ine 'th165.exe') {
        throw '原作の th165.exe を選択してください。'
    }

    $manifestPath = Join-Path $PSScriptRoot 'teleport-patch.json'
    $patch = Get-Content -Raw -LiteralPath $manifestPath -Encoding UTF8 | ConvertFrom-Json
    if ($patch.format -ne 2) {
        throw 'このパッチ形式には対応していません。ZIPを展開し直してください。'
    }
    $original = [IO.File]::ReadAllBytes($source)
    if ($original.Length -ne $patch.source_size -or (Get-Sha256 $original) -cne $patch.source_sha256) {
        throw 'この th165.exe はパッチの対応版と一致しません。この配布版は確認済みの通常版 v1.00a に対応しています。'
    }

    if (-not $SaveMode) {
        Add-Type -AssemblyName System.Windows.Forms
        $choice = [System.Windows.Forms.MessageBox]::Show(
            "保存先を選んでください。`n`nはい：Mod専用のセーブを使う`nいいえ：通常版とセーブを共有する",
            'th165_easy_teleport',
            [System.Windows.Forms.MessageBoxButtons]::YesNoCancel,
            [System.Windows.Forms.MessageBoxIcon]::Question,
            [System.Windows.Forms.MessageBoxDefaultButton]::Button1
        )
        switch ($choice) {
            'Yes' { $SaveMode = 'Separate' }
            'No' { $SaveMode = 'Shared' }
            default { return }
        }
    }
    $saveLabel = if ($SaveMode -eq 'Separate') { 'Mod専用' } else { '通常版と共有' }
    $keysForMode = $patch.variants.($SaveMode.ToLowerInvariant())
    $variantProperty = $keysForMode.PSObject.Properties[$Key.ToUpperInvariant()]
    if ($null -eq $variantProperty) {
        $keys = $keysForMode.PSObject.Properties.Name -join ', '
        throw "指定できるキーボードキーは $keys です。"
    }
    $variant = $variantProperty.Value


    $extra = Convert-HexToBytes $variant.append
    $result = [byte[]]::new($original.Length + $extra.Length)
    [Array]::Copy($original, $result, $original.Length)
    [Array]::Copy($extra, 0, $result, $original.Length, $extra.Length)
    foreach ($write in $variant.writes) {
        $offset = [int] $write[0]
        $bytes = Convert-HexToBytes $write[1]
        if ($offset -lt 0 -or $offset -gt $original.Length - $bytes.Length) {
            throw 'パッチデータに範囲外の書き込みが含まれています。'
        }
        [Array]::Copy($bytes, 0, $result, $offset, $bytes.Length)
    }
    if ((Get-Sha256 $result) -cne $variant.sha256) {
        throw '生成したデータが照合結果と一致しません。ZIPを展開し直してください。'
    }

    $directory = [IO.Path]::GetDirectoryName($source)
    $destination = Join-Path $directory 'th165_easy_teleport.exe'
    $existing = [IO.File]::Exists($destination)
    if ($existing) {
        $signature = Convert-HexToBytes $patch.signature
        $current = [IO.File]::ReadAllBytes($destination)
        if ($current.Length -lt ($original.Length + $signature.Length) -or
            [BitConverter]::ToString($current, $original.Length, $signature.Length) -cne [BitConverter]::ToString($signature)) {
            throw '同名の別ファイルがあるため、th165_easy_teleport.exe を生成できません。'
        }
        if ((Get-Sha256 $current) -ceq $variant.sha256) {
            Write-Host "作成済みです。保存先の設定は $saveLabel です。 $destination"
            return
        }
    }

    $temporary = Join-Path $directory ('teleport-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllBytes($temporary, $result)
        if ($existing) {
            [IO.File]::Replace($temporary, $destination, [NullString]::Value)
        } else {
            [IO.File]::Move($temporary, $destination)
        }
    } finally {
        [IO.File]::Delete($temporary)
    }
    Write-Host "作成しました。保存先の設定は $saveLabel です。 $destination"
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
