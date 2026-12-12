"""Tool suite assembly."""
from __future__ import annotations

from typing import Any, Dict

from .registry import Tool, ToolContext, ToolRegistry, ToolResult, fail, ok

__all__ = ["Tool", "ToolContext", "ToolRegistry", "ToolResult", "ok", "fail", "build_registry"]


def build_registry(services: Dict[str, Any]) -> ToolRegistry:
    from . import (
        autonomy_tools,
        business_tools,
        checklist_tools,
        computer_tools,
        countdown_tools,
        dev_tools,
        device_tools,
        directions_tools,
        discord_tools,
        reminder_tools,
        ui_tools,
        control_tools,
        document_tools,
        email_tools,
        everyday_tools,
        file_tools,
        integration_tools,
        intelligence_tools,
        lesson_tools,
        memory_tools,
        os_tools,
        personal_tools,
        project_tools,
        app_tools,
        operate_tools,
        review_tools,
        security_tools,
        remote_tools,
        screen_tools,
        knowledge_tools,
        builder_tools,
        browser_tools,
        calendar_tools,
        browser_data_tools,
        personal_assistant_tools,
        system_extra_tools,
        loop_tools,
        mail_assistant_tools,
        photo_tools,
        brain_tools,
        workout_tools,
        selfedit_tools,
        skill_tools,
        specialist_tools,
        system_tools,
        web_tools,
        workspace_tools,
        work_tools,
        writer_tools,
        twin_tools,
        reliability_tools,
        voice_tools,
        research_extra_tools,
        search_tools,
        privacy_tools,
        file_check_tools,
        site_tools,
        custom_page_tools,
        self_tools,
        leaving_tools,
        models3d_tools,
        about_tools,
        sports_tools,
        night_tools,
    )

    registry = ToolRegistry(ToolContext(**services))
    for module in (system_tools, file_tools, web_tools, work_tools, personal_tools, calendar_tools,
                   integration_tools, intelligence_tools, os_tools, selfedit_tools,
                   workspace_tools, business_tools, autonomy_tools, skill_tools,
                   document_tools, email_tools, countdown_tools, reminder_tools, ui_tools, control_tools, everyday_tools,
                   discord_tools, checklist_tools, project_tools,
                   app_tools, operate_tools, review_tools, security_tools, remote_tools, screen_tools, knowledge_tools, builder_tools, browser_tools,
                   browser_data_tools, personal_assistant_tools,
                   system_extra_tools, loop_tools, mail_assistant_tools, photo_tools, brain_tools, workout_tools,
                   lesson_tools, specialist_tools, memory_tools, directions_tools, computer_tools, dev_tools, device_tools,
                   twin_tools, reliability_tools, voice_tools, research_extra_tools, search_tools,
                   privacy_tools, file_check_tools, site_tools, custom_page_tools, self_tools, leaving_tools, models3d_tools, writer_tools,
                   about_tools, sports_tools, night_tools):
        module.register(registry)
    return registry
