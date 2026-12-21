#requires -Modules @{ ModuleName = 'Pester'; ModuleVersion = '5.0.0' }
# Offline tests for ADR 0049 four-pillar adopter vault scaffolding in vault/avd_second_brain.ps1
# and vault/template/scripts/check_vault_health.py.

BeforeAll {
    $script:RepoRoot = Split-Path -Parent $PSScriptRoot
    $script:VaultScript = Join-Path $script:RepoRoot 'vault/avd_second_brain.ps1'
    $script:PythonExe = if (Get-Command 'python3' -ErrorAction SilentlyContinue) {
        'python3'
    } elseif (Get-Command 'py' -ErrorAction SilentlyContinue) {
        'py'
    } else {
        'python'
    }
    $script:PythonPrefix = if ($script:PythonExe -eq 'py') { @('-3') } else { @() }
}

Describe 'avd_second_brain.ps1 four-pillar vault initialization and hygiene' {
    It 'scaffolds routing.yaml, recipes/, scripts/check_vault_health.py, and standard folders without overwriting human edits' {
        $vaultPath = Join-Path $TestDrive 'estate-vault-init'
        & $script:VaultScript -BrainPath $vaultPath -Init

        foreach ($rel in @(
            'README.md',
            'routing.yaml',
            'recipes/README.md',
            'recipes/daily-triage.md',
            'recipes/diagnose-incident.md',
            'recipes/pre-change-blast-radius.md',
            'recipes/promote-lesson.md',
            'scripts/check_vault_health.py',
            'inbox',
            'decisions',
            'runbooks',
            'lessons',
            'environments'
        )) {
            Test-Path -LiteralPath (Join-Path $vaultPath $rel) | Should -BeTrue -Because "expected '$rel' to be scaffolded by -Init"
        }

        # Human edits and inbox quick notes must never be overwritten on subsequent -Init runs.
        $routingPath = Join-Path $vaultPath 'routing.yaml'
        $recipePath = Join-Path $vaultPath 'recipes/daily-triage.md'
        $inboxNote = Join-Path $vaultPath 'inbox/quick-note.md'
        Set-Content -LiteralPath $routingPath -Value '# human-custom-routing' -Encoding utf8
        Set-Content -LiteralPath $recipePath -Value '# human-custom-recipe' -Encoding utf8
        Set-Content -LiteralPath $inboxNote -Value '# human quick capture' -Encoding utf8

        & $script:VaultScript -BrainPath $vaultPath -Init

        (Get-Content -LiteralPath $routingPath -Raw).Trim() | Should -Be '# human-custom-routing'
        (Get-Content -LiteralPath $recipePath -Raw).Trim() | Should -Be '# human-custom-recipe'
        (Get-Content -LiteralPath $inboxNote -Raw).Trim() | Should -Be '# human quick capture'
    }

    It 'keeps drift/ and health-history/ after a single snapshot ingest and passes check_vault_health.py' {
        $vaultPath = Join-Path $TestDrive 'estate-vault-ingest'
        $pkgDir = Join-Path $TestDrive 'avd-current-state-20261201T120000'
        $subDir = Join-Path $pkgDir 'Contoso_Lab'
        New-Item -ItemType Directory -Path $subDir -Force | Out-Null

        $manifest = [ordered]@{
            PackageName         = 'avd-current-state-20261201T120000'
            GeneratedUtc        = '2026-12-01T12:00:00Z'
            SubscriptionDetails = @(
                [ordered]@{
                    SubscriptionId   = '00000000-0000-0000-0000-000000000001'
                    SubscriptionName = 'Contoso Lab'
                    Status           = 'Collected'
                }
            )
        }
        ($manifest | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath (Join-Path $pkgDir 'manifest.json') -Encoding utf8

        $hostPools = @(
            [ordered]@{
                Name              = 'hp-lab-01'
                ResourceGroupName = 'rg-avd-lab'
                Location          = 'eastus2'
                HostPoolType      = 'Pooled'
                LoadBalancerType  = 'BreadthFirst'
                MaxSessionLimit   = 8
            }
        )
        ($hostPools | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath (Join-Path $subDir 'avd-host-pools.json') -Encoding utf8

        & $script:VaultScript -BrainPath $vaultPath -Init
        & $script:VaultScript -BrainPath $vaultPath -PackagePath $pkgDir

        $envDir = Join-Path $vaultPath 'environments/contoso-lab'
        Test-Path -LiteralPath (Join-Path $envDir 'drift') -PathType Container | Should -BeTrue
        Test-Path -LiteralPath (Join-Path $envDir 'health-history') -PathType Container | Should -BeTrue
        Test-Path -LiteralPath (Join-Path $envDir 'snapshots') -PathType Container | Should -BeTrue
        @(Get-ChildItem -LiteralPath (Join-Path $vaultPath 'inbox') -Filter 'health-*.md' -File).Count | Should -Be 0

        $healthScript = Join-Path $vaultPath 'scripts/check_vault_health.py'
        $healthOut = & $script:PythonExe @($script:PythonPrefix + @($healthScript, '--root', $vaultPath)) 2>&1
        $LASTEXITCODE | Should -Be 0 -Because ($healthOut -join "`n")
        ($healthOut -join "`n") | Should -Match '0 error\(s\)'

        # Automated health-*.md dropped in inbox/ must fail inbox hygiene check.
        Set-Content -LiteralPath (Join-Path $vaultPath 'inbox/health-2026-12-01.md') -Value '# automated health archive' -Encoding utf8
        $failOut = & $script:PythonExe @($script:PythonPrefix + @($healthScript, '--root', $vaultPath)) 2>&1
        $LASTEXITCODE | Should -Be 1
        ($failOut -join "`n") | Should -Match 'inbox hygiene'
    }
}
