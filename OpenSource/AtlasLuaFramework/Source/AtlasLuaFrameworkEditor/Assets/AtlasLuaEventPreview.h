// Copyright Callback LLP. All Rights Reserved.
#pragma once

#include "Components/AtlasLuaComponent.h"
#include "AtlasLuaEventPreview.generated.h"

/** Scratch data for a single script editor. Running a preview never dispatches gameplay signals. */
UCLASS(Transient)
class UAtlasLuaEventPreview : public UObject
{
    GENERATED_BODY()

public:
    UPROPERTY(EditAnywhere, Category="Test Event") FGameplayTag Event;
    UPROPERTY(EditAnywhere, Category="Test Event") double Number = 0;
    UPROPERTY(EditAnywhere, Category="Test Event") FString Text;
    UPROPERTY(EditAnywhere, Category="Test Event", meta=(MultiLine=true)) FString StartingState = TEXT("{}");
    UPROPERTY(EditAnywhere, Category="Test Event") TMap<FGameplayTag, FAtlasVariantValue> Context;

    UPROPERTY(VisibleAnywhere, Category="Result") FString NextState;
    UPROPERTY(VisibleAnywhere, Category="Result") TArray<FAtlasLuaSignal> Signals;
    UPROPERTY(VisibleAnywhere, Category="Result") FString Error;

    UFUNCTION(BlueprintCallable, Category="Lua|Editor") bool RunTestEvent(UAtlasLuaScript* Script);
};
