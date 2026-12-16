"""Transient on-device Mandarin dictation for the local canvas composer."""
from __future__ import annotations

import base64
import binascii
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
from functools import lru_cache

SAMPLE_RATE = 16_000
MAX_SECONDS = 60
HEADER = struct.Struct('<4sI4s4sIHHIIHH4sI')
MIN_BYTES = HEADER.size + SAMPLE_RATE // 2  # A quarter second of mono PCM.
MAX_BYTES = HEADER.size + SAMPLE_RATE * 2 * MAX_SECONDS
SLOTS = threading.BoundedSemaphore(1)

# All commands are fixed. The recording goes through stdin as bytes, never as
# a file path or in the command line. System.Speech works offline.
_SETUP = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Speech
$culture = [Globalization.CultureInfo]::GetCultureInfo('zh-CN')
"""
_PROBE = _SETUP + r"""
$engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($culture)
try { $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new()) }
finally { $engine.Dispose() }
"""
_RECOGNIZE = _SETUP + r"""
$engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($culture)
$memory = [IO.MemoryStream]::new()
try {
  $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
  [Console]::OpenStandardInput().CopyTo($memory)
  $memory.Position = 0
  $engine.SetInputToWaveStream($memory)
  Register-ObjectEvent -InputObject $engine -EventName SpeechRecognized -SourceIdentifier Words | Out-Null
  Register-ObjectEvent -InputObject $engine -EventName RecognizeCompleted -SourceIdentifier Finished | Out-Null
  $engine.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
  while ($null -ne ($event = Wait-Event -Timeout 15)) {
    Remove-Event -EventIdentifier $event.EventIdentifier
    if ($event.SourceIdentifier -eq 'Finished') {
      if ($event.SourceEventArgs.Error) { throw $event.SourceEventArgs.Error }
      exit 0
    }
    [Console]::WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($event.SourceEventArgs.Result.Text)))
  }
  exit 2
} finally { $engine.Dispose(); $memory.Dispose() }
"""


def _powershell(script, audio=b'', timeout=5):
    root = Path(os.environ.get('SystemRoot') or r'C:\Windows')
    binary = root / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    return subprocess.run(
        [str(binary), '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
        input=audio, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


@lru_cache(maxsize=1)
def available():
    if sys.platform != 'win32':
        return False
    try:
        return _powershell(_PROBE).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def valid_recording(audio):
    size = len(audio)
    if not MIN_BYTES <= size <= MAX_BYTES or size % 2:
        return False
    return HEADER.unpack_from(audio) == (
        b'RIFF', size - 8, b'WAVE', b'fmt ', 16, 1, 1, SAMPLE_RATE,
        SAMPLE_RATE * 2, 2, 16, b'data', size - HEADER.size,
    )


def recognize(audio):
    result = _powershell(_RECOGNIZE, audio, timeout=18)
    if result.returncode == 2:
        raise subprocess.TimeoutExpired('Windows dictation', 18)
    if result.returncode:
        raise RuntimeError('Windows dictation failed')
    try:
        lines = [base64.b64decode(line, validate=True).decode('utf-8').strip()
                 for line in result.stdout.splitlines()]
    except (binascii.Error, UnicodeError) as error:
        raise RuntimeError('Invalid Windows dictation result') from error
    return ' '.join(filter(None, lines))[:4000]

