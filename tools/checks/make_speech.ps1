Add-Type -AssemblyName System.Speech
$out = 'D:\EIE_Minutes\e2e\speech.wav'
New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($out, $fmt)
$s.Speak('Welcome to the weekly project meeting. The first item is the site schedule. We decided to move the concrete pour to Monday.')
$s.Speak('Sam will send the revised drawings to the client by Friday. There is one open question about the crane hire. Thank you everyone.')
$s.Dispose()
(Get-Item $out).Length
