<?php

declare(strict_types=1);

namespace Hookstride;

final class HookstrideException extends \RuntimeException
{
    public function __construct(public readonly int $status)
    {
        parent::__construct("Hookstride event request failed (HTTP {$status}).", $status);
    }
}
