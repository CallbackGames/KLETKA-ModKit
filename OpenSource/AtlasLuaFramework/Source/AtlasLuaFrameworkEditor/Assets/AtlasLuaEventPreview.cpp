// Copyright Callback LLP. All Rights Reserved.
#include "Assets/AtlasLuaEventPreview.h"
#include "Internal/AtlasLuaExecution.h"
#include "Scripts/AtlasLuaScript.h"

bool UAtlasLuaEventPreview::RunTestEvent(UAtlasLuaScript* Script)
{
    NextState.Reset();
    Signals.Reset();
    Error.Reset();
    if (!Script || !Event.IsValid())
    {
        Error = TEXT("Select a script and a registered event tag.");
        return false;
    }

    FAtlasVariantStore InputContext;
    if (Script->ApiVersion == 2)
    {
        for (const auto& Entry : Context)
        {
            if (!InputContext.Set(Entry.Key, Entry.Value))
            {
                Error = FString::Printf(TEXT("Invalid context key or value: %s."), *Entry.Key.ToString());
                return false;
            }
        }
    }
    return AtlasLuaExecution::Execute(*Script, Event.ToString(), Number, Text, StartingState,
        NextState, Signals, Error, false, Script->ApiVersion == 2 ? &InputContext : nullptr);
}
