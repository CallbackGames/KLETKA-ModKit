// Copyright Callback LLP. All Rights Reserved.
#include "Modules/ModuleManager.h"
#include "Assets/AtlasLuaEventPreview.h"
#include "Scripts/AtlasLuaScript.h"
#include "DetailCategoryBuilder.h"
#include "DetailLayoutBuilder.h"
#include "DetailWidgetRow.h"
#include "IDetailCustomization.h"
#include "IDetailPropertyRow.h"
#include "PropertyEditorModule.h"
#include "PropertyHandle.h"
#include "UObject/StrongObjectPtr.h"
#include "Widgets/Input/SButton.h"
#include "Widgets/DeclarativeSyntaxSupport.h"
#include "Widgets/Input/SMultiLineEditableTextBox.h"
#include "Widgets/SBoxPanel.h"

#define LOCTEXT_NAMESPACE "AtlasLuaScriptDetails"
namespace
{
class FLuaScriptDetails final : public IDetailCustomization
{
public:
    void CustomizeDetails(IDetailLayoutBuilder& Details) override
    {
        TArray<TWeakObjectPtr<UObject>> Objects;
        Details.GetObjectsBeingCustomized(Objects);
        if (Objects.Num() != 1) return;
        const TWeakObjectPtr<UAtlasLuaScript> Script(Cast<UAtlasLuaScript>(Objects[0].Get()));
        if (!Script.IsValid()) return;

        auto Preview = MakeShared<TStrongObjectPtr<UAtlasLuaEventPreview>>(NewObject<UAtlasLuaEventPreview>());
        TArray<UObject*> ExternalObjects{Preview->Get()};
        auto& Panel = Details.EditCategory(TEXT("Test Event"), LOCTEXT("Panel", "Test Event"));
        Panel.AddExternalObjectProperty(ExternalObjects, GET_MEMBER_NAME_CHECKED(UAtlasLuaEventPreview, Event));
        Panel.AddExternalObjectProperty(ExternalObjects, GET_MEMBER_NAME_CHECKED(UAtlasLuaEventPreview, Number));
        Panel.AddExternalObjectProperty(ExternalObjects, GET_MEMBER_NAME_CHECKED(UAtlasLuaEventPreview, Text));
        auto* StateRow = Panel.AddExternalObjectProperty(ExternalObjects, GET_MEMBER_NAME_CHECKED(UAtlasLuaEventPreview, StartingState));
        auto* ContextRow = Panel.AddExternalObjectProperty(ExternalObjects, GET_MEMBER_NAME_CHECKED(UAtlasLuaEventPreview, Context));
        if (ContextRow)
        {
            ContextRow->Visibility(TAttribute<EVisibility>::CreateLambda([Script]() {
                return Script.IsValid() && Script->ApiVersion == 2 ? EVisibility::Visible : EVisibility::Collapsed;
            }));
        }
        TSharedPtr<IPropertyHandle> State = StateRow ? StateRow->GetPropertyHandle() : nullptr;
        Panel.AddCustomRow(LOCTEXT("Run", "Run Test Event")).WholeRowContent()
        [
            SNew(SHorizontalBox)
            + SHorizontalBox::Slot().AutoWidth()
            [
                SNew(SButton).Text(LOCTEXT("Run", "Run Test Event"))
                .OnClicked_Lambda([Preview, Script]() {
                    Preview->Get()->RunTestEvent(Script.Get());
                    return FReply::Handled();
                })
            ]
            + SHorizontalBox::Slot().AutoWidth().Padding(4, 0)
            [
                SNew(SButton).Text(LOCTEXT("Reuse", "Use Result as Input"))
                .IsEnabled_Lambda([Preview, State]() { return State.IsValid() && !Preview->Get()->NextState.IsEmpty(); })
                .OnClicked_Lambda([Preview, State]() {
                    if (State) State->SetValue(Preview->Get()->NextState);
                    return FReply::Handled();
                })
            ]
        ];
        Panel.AddCustomRow(LOCTEXT("Result", "Result")).WholeRowContent()
        [
            SNew(SMultiLineEditableTextBox).IsReadOnly(true).AutoWrapText(true)
            .Visibility_Lambda([Preview]() {
                const auto* Data = Preview->Get();
                return Data->NextState.IsEmpty() && Data->Error.IsEmpty() ? EVisibility::Collapsed : EVisibility::Visible;
            })
            .Text_Lambda([Preview]() {
                const auto* Data = Preview->Get();
                if (!Data->Error.IsEmpty()) return FText::FromString(Data->Error);
                FString Output = FText::Format(LOCTEXT("Outputs", "Next State\n{0}\nSignals ({1})"),
                    FText::FromString(Data->NextState), FText::AsNumber(Data->Signals.Num())).ToString();
                for (const FAtlasLuaSignal& Signal : Data->Signals)
                {
                    Output += FString::Printf(TEXT("\n%s   %s   %s"), *Signal.Channel.ToString(),
                        *FString::SanitizeFloat(Signal.Number), *Signal.Text);
                }
                return FText::FromString(Output);
            })
        ];
    }
};

class FAtlasLuaEditorModule final : public IModuleInterface
{
    void StartupModule() override
    {
        auto& Properties = FModuleManager::LoadModuleChecked<FPropertyEditorModule>("PropertyEditor");
        Properties.RegisterCustomClassLayout(UAtlasLuaScript::StaticClass()->GetFName(),
            FOnGetDetailCustomizationInstance::CreateLambda([]() { return MakeShared<FLuaScriptDetails>(); }));
    }
    void ShutdownModule() override
    {
        if (auto* Properties = FModuleManager::GetModulePtr<FPropertyEditorModule>("PropertyEditor"))
        {
            Properties->UnregisterCustomClassLayout(TEXT("AtlasLuaScript"));
        }
    }
};
}
IMPLEMENT_MODULE(FAtlasLuaEditorModule, AtlasLuaFrameworkEditor)
#undef LOCTEXT_NAMESPACE
