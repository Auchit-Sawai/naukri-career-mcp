#!/usr/bin/env python3
"""
Naukri Career Management MCP Server
====================================
Main entry point for the MCP server that exposes Naukri automation tools.
Uses MCP 2.3.0+ API with MCPServer and @tool() decorator registration.
"""

import asyncio
import functools
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from mcp.server.mcpserver import MCPServer
from mcp.server.stdio import stdio_server
from mcp import types

from naukri_mcp.tools.profile_tools import ProfileTools
from naukri_mcp.tools.job_tools import JobTools
from naukri_mcp.tools.application_tools import ApplicationTools
from naukri_mcp.tools.resume_tools import ResumeTools
from naukri_mcp.db.database import DatabaseManager
from naukri_mcp.browser.manager import BrowserManager

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(sys.stderr),
        logging.FileHandler("naukri_mcp.log")
    ]
)
logger = logging.getLogger(__name__)


OFFLINE_TOOLS = {
    "naukri_parse_resume", "naukri_track_application", "naukri_update_application_status",
    "naukri_get_applications", "naukri_get_application_stats", "naukri_export_data",
}


class NaukriMCPServer:
    """Main MCP Server for Naukri Career Management using MCP 2.3.0+ API."""

    def __init__(self):
        # Use MCPServer which has built-in tool management
        self.server = MCPServer(
            name="naukri-career-management",
            version="0.1.0",
            description="Naukri.com career management: profile optimization, job search, application tracking, resume tailoring"
        )
        self.db: Optional[DatabaseManager] = None
        self.browser: Optional[BrowserManager] = None
        self.profile_tools: Optional[ProfileTools] = None
        self.job_tools: Optional[JobTools] = None
        self.application_tools: Optional[ApplicationTools] = None
        self.resume_tools: Optional[ResumeTools] = None
        self._initialized = False

    async def initialize(self, config: Dict[str, Any]) -> None:
        """Initialize all components."""
        if self._initialized:
            return

        logger.info("Initializing Naukri MCP Server...")
        self.config = config

        # Initialize database
        db_path = os.path.expandvars(os.path.expanduser(config.get("database_path", os.environ.get("NAUKRI_DB_PATH", "naukri_career.db"))))
        self.db = DatabaseManager(db_path)
        await self.db.initialize()
        logger.info(f"Database initialized: {db_path}")

        # Initialize browser manager
        headless = config.get("headless", True)
        browser_profile_dir = os.path.expandvars(os.path.expanduser(config.get("browser_profile_dir", os.environ.get("NAUKRI_BROWSER_PROFILE_DIR", "")))) or None
        cdp_url = config.get("cdp_url") or os.environ.get("NAUKRI_CDP_URL") or None
        self.browser = BrowserManager(headless=headless, profile_dir=browser_profile_dir, cdp_url=cdp_url)
        # The browser starts on first use (ensure_started), so offline tools work without one
        # and a missing Chromium / closed debug browser no longer kills the whole server.
        logger.info(f"Browser deferred (headless={headless}, profile_dir={browser_profile_dir}, cdp_url={cdp_url})")

        # Initialize tool modules
        self.profile_tools = ProfileTools(self.db, self.browser)
        self.job_tools = JobTools(self.db, self.browser)
        self.application_tools = ApplicationTools(self.db, self.browser)
        self.resume_tools = ResumeTools(self.db)

        # Register all tools using MCP 2.3.0 API
        self._register_tools()

        self._initialized = True
        logger.info("Naukri MCP Server initialized successfully")

    def _register_tools(self) -> None:
        """Register all MCP tools using @server.tool() decorator."""

        def tool_wrapper(func):
            """Wrap tool function to catch exceptions and return error strings."""
            @functools.wraps(func)
            async def wrapper(*args, **kwargs) -> str:
                try:
                    if func.__name__ not in OFFLINE_TOOLS:
                        await self.browser.ensure_started()
                    return await func(*args, **kwargs)
                except Exception as e:
                    logger.exception(f"Error in tool {func.__name__}")
                    return f"Error: {str(e)}"
            return wrapper

        # --- Profile Management Tools ---

        @self.server.tool(
            name="naukri_audit_profile",
            description="Audit Naukri profile for completeness, missing sections, and optimization opportunities. Compares against resume if provided."
        )
        @tool_wrapper
        async def naukri_audit_profile(
            profile_url: Optional[str] = None,
            resume_path: Optional[str] = None
        ) -> str:
            return await self.profile_tools.audit_profile(profile_url, resume_path)

        @self.server.tool(
            name="naukri_get_profile",
            description="Fetch and parse current Naukri profile data including headline, summary, skills, experience, education, certifications, projects, and preferences."
        )
        @tool_wrapper
        async def naukri_get_profile(
            profile_url: Optional[str] = None
        ) -> str:
            return await self.profile_tools.get_profile(profile_url)

        @self.server.tool(
            name="naukri_propose_profile_changes",
            description="Propose optimized profile changes (headline, summary, skills, experience, preferences) based on resume and target roles. Returns proposal for review - does NOT apply changes."
        )
        @tool_wrapper
        async def naukri_propose_profile_changes(
            resume_path: str,
            target_roles: Optional[List[str]] = None,
            target_industries: Optional[List[str]] = None
        ) -> str:
            return await self.profile_tools.propose_profile_changes(resume_path, target_roles, target_industries)

        @self.server.tool(
            name="naukri_apply_profile_changes",
            description="Apply approved profile changes to Naukri.com. Requires explicit confirmation. Shows proposed changes before applying."
        )
        @tool_wrapper
        async def naukri_apply_profile_changes(
            proposal_id: int,
            confirm: bool
        ) -> str:
            return await self.profile_tools.apply_profile_changes({"proposal_id": proposal_id}, confirm)

        @self.server.tool(
            name="naukri_update_headline",
            description="Replace the resume headline (5+ words, max 250 chars). Snapshot first, read back after. Requires confirm=true."
        )
        @tool_wrapper
        async def naukri_update_headline(
            new_headline: str,
            confirm: bool
        ) -> str:
            return await self.profile_tools.update_headline(new_headline, confirm)

        @self.server.tool(
            name="naukri_update_summary",
            description="Replace the profile summary (max 1000 chars). Snapshot first, read back after. Requires confirm=true."
        )
        @tool_wrapper
        async def naukri_update_summary(
            new_summary: str,
            confirm: bool
        ) -> str:
            return await self.profile_tools.update_summary(new_summary, confirm)

        @self.server.tool(
            name="naukri_update_skills",
            description="Set key skills to EXACTLY this list (max 15 skills, about 250 chars in total): removes chips not in the list, adds missing ones by picking Naukri's exact suggestion; reports skipped ones. Requires confirm=true."
        )
        @tool_wrapper
        async def naukri_update_skills(
            skills: List[str],
            confirm: bool
        ) -> str:
            return await self.profile_tools.update_skills(skills, confirm)

        @self.server.tool(
            name="naukri_list_profile_entries",
            description="List the employment entries and projects on the Naukri profile (titles, dates, notice period) as they appear now. Read-only; use before updating one."
        )
        @tool_wrapper
        async def naukri_list_profile_entries() -> str:
            return await self.profile_tools.list_entries()

        @self.server.tool(
            name="naukri_update_employment_description",
            description="Replace the job description of ONE employment entry (matched by text in its title/company). Max 4000 chars, newlines kept. Saves a profile snapshot first, keeps a previous job 'previous', and after Save compares every employment date and the notice period; any change is reported as WARNING. Requires confirm=true."
        )
        @tool_wrapper
        async def naukri_update_employment_description(title_contains: str, description: str, confirm: bool) -> str:
            return await self.profile_tools.update_employment_description(title_contains, description, confirm)

        @self.server.tool(
            name="naukri_review_nvites",
            description="Read every NVite (recruiter invite) in the Naukri inbox, open each one, extract recruiter e-mails and phone numbers, score the fit against the candidate/targets in the config, and Naukri's own job match score from each job page (3+ matched or Keyskills matched = MUST APPLY), and return an ACTION LIST: MUST APPLY / APPLY / EMAIL (follow-up) / CALL / MAYBE / WAIT / SKIP, with reasons, JD skill gaps, call notes and DRAFT e-mails (never sent). Read-only on Naukri: only clicks the invite cards (marks them read), never Apply or Not interested. Saves the report (.md) and every JD (.json) to reports_dir."
        )
        @tool_wrapper
        async def naukri_review_nvites(max_items: int = 80, only_unread: bool = False, check_match_score: bool = True) -> str:
            from .browser.inbox import InboxReader
            from .tools.nvite_tools import build_report
            items = await InboxReader(self.browser.page).read_all(max_items=max_items, only_unread=only_unread)
            if check_match_score:
                for it in items:
                    if not it.get("job_url"):
                        continue
                    try:
                        jd = await self.browser.get_job_details(it["job_url"])
                        it["match_score"] = jd.get("match_score") or []
                        it["company_site_apply"] = jd.get("company_site_apply", False)
                        it["applied"] = it.get("applied") or jd.get("applied", False)
                    except Exception as e:
                        logger.warning(f"match score not read for {it['job_url']}: {e}")
            out_dir = Path(os.path.expanduser(self.config.get("reports_dir") or "~/.naukri_mcp_snapshots"))
            if not self.config.get("candidate") or not self.config.get("targets"):
                note = "NOTE: no 'candidate'/'targets' in naukri_mcp_config.json, so scoring uses generic defaults.\n\n"
            else:
                note = ""
            return note + build_report(items, self.config, out_dir)

        @self.server.tool(
            name="naukri_repair_employment_dates",
            description="Repair employment status: make the entry matching current_title_contains the CURRENT job (with notice, e.g. '2 Months') and give previous jobs that wrongly show 'to Present' their end date via previous_end_dates, e.g. {\"Acme\": \"Jan 2023\"}. Use after a WARNING from naukri_update_employment_description. Requires confirm=true."
        )
        @tool_wrapper
        async def naukri_repair_employment_dates(current_title_contains: str, confirm: bool, notice: Optional[str] = None,
                                                 previous_end_dates: Optional[Dict[str, str]] = None) -> str:
            return await self.profile_tools.repair_employment_dates(current_title_contains, notice, previous_end_dates, confirm)

        @self.server.tool(
            name="naukri_update_project",
            description="Change ONE existing project (matched by text in its title): any of details, client text, skills-used text; omitted fields are kept. Snapshot first; after Save the details and the client are read back (Naukri's client suggester can swap the client for another company). Requires confirm=true."
        )
        @tool_wrapper
        async def naukri_update_project(title_contains: str, confirm: bool, details: Optional[str] = None,
                                        skills_used: Optional[str] = None, client: Optional[str] = None) -> str:
            return await self.profile_tools.update_project(title_contains, details, skills_used, client, confirm)

        @self.server.tool(
            name="naukri_add_project",
            description="Add a new project. start_month/end_month as Naukri shows them (Jan..Dec). tag = employment label exactly as Naukri lists it, e.g. 'Data Analyst - Acme Corp'. Refuses a duplicate title. Requires confirm=true."
        )
        @tool_wrapper
        async def naukri_add_project(title: str, details: str, start_year: str, start_month: str, confirm: bool,
                                     in_progress: bool = True, end_year: Optional[str] = None, end_month: Optional[str] = None,
                                     client: Optional[str] = None, tag: Optional[str] = None) -> str:
            return await self.profile_tools.add_project(confirm, title=title, details=details, start_year=start_year,
                                                        start_month=start_month, in_progress=in_progress, end_year=end_year,
                                                        end_month=end_month, client=client, tag=tag)

        @self.server.tool(
            name="naukri_upload_resume",
            description="Upload a resume file (pdf/doc/docx/rtf, max 2 MB) to Naukri; it REPLACES the current resume. Verifies the new file name shows on the profile. Requires confirm=true."
        )
        @tool_wrapper
        async def naukri_upload_resume(file_path: str, confirm: bool) -> str:
            return await self.profile_tools.upload_resume(file_path, confirm)

        @self.server.tool(
            name="naukri_update_preferences",
            description="Update job preferences (titles, locations, industries, salary). Note: May require manual Naukri UI interaction."
        )
        @tool_wrapper
        async def naukri_update_preferences(
            preferences: Dict[str, Any],
            confirm: bool
        ) -> str:
            return await self.profile_tools.update_preferences(preferences, confirm)

        # --- Job Search Tools ---

        @self.server.tool(
            name="naukri_search_jobs",
            description="Search Naukri.com for jobs matching criteria. Returns job listings with basic info."
        )
        @tool_wrapper
        async def naukri_search_jobs(
            keywords: Optional[List[str]] = None,
            location: Optional[str] = None,
            experience_min: Optional[int] = None,
            experience_max: Optional[int] = None,
            salary_min: Optional[float] = None,
            job_types: Optional[List[str]] = None,
            companies: Optional[List[str]] = None,
            posted_within_days: int = 30,
            limit: int = 50
        ) -> str:
            return await self.job_tools.search_jobs(
                keywords=keywords,
                location=location,
                experience_min=experience_min,
                experience_max=experience_max,
                salary_min=salary_min,
                job_types=job_types,
                companies=companies,
                posted_within_days=posted_within_days,
                limit=limit
            )

        @self.server.tool(
            name="naukri_get_job_details",
            description="Get detailed job description from a Naukri job posting URL including requirements, skills, and company info."
        )
        @tool_wrapper
        async def naukri_get_job_details(
            job_url: str
        ) -> str:
            return await self.job_tools.get_job_details(job_url)

        @self.server.tool(
            name="naukri_match_job_to_resume",
            description="Match a job description against resume and calculate compatibility score with detailed skill gap analysis."
        )
        @tool_wrapper
        async def naukri_match_job_to_resume(
            job_url: str,
            resume_path: str,
            job_data: Optional[Dict[str, Any]] = None
        ) -> str:
            return await self.job_tools.match_job_to_resume(job_url, resume_path, job_data)

        @self.server.tool(
            name="naukri_find_matching_jobs",
            description="Search jobs and automatically match against resume, returning only jobs above minimum match score."
        )
        @tool_wrapper
        async def naukri_find_matching_jobs(
            resume_path: str,
            keywords: Optional[List[str]] = None,
            location: Optional[str] = None,
            min_match_score: float = 70.0,
            limit: int = 20
        ) -> str:
            return await self.job_tools.find_matching_jobs(
                resume_path=resume_path,
                keywords=keywords,
                location=location,
                min_match_score=min_match_score,
                limit=limit
            )

        # --- Application Tracking Tools ---

        @self.server.tool(
            name="naukri_track_application",
            description="Record a job application in local database with job details, match score, and notes."
        )
        @tool_wrapper
        async def naukri_track_application(
            job_url: str,
            job_title: str,
            company: str,
            location: Optional[str] = None,
            applied_date: Optional[str] = None,
            status: str = "applied",
            match_score: Optional[float] = None,
            notes: Optional[str] = None
        ) -> str:
            return await self.application_tools.track_application(
                job_url=job_url,
                job_title=job_title,
                company=company,
                location=location,
                applied_date=applied_date,
                status=status,
                match_score=match_score,
                notes=notes
            )

        @self.server.tool(
            name="naukri_update_application_status",
            description="Update application status and add interview rounds, recruiter communications, and notes."
        )
        @tool_wrapper
        async def naukri_update_application_status(
            application_id: int,
            status: str,
            interview_round: Optional[int] = None,
            interview_date: Optional[str] = None,
            interview_type: Optional[str] = None,
            recruiter_name: Optional[str] = None,
            recruiter_contact: Optional[str] = None,
            notes: Optional[str] = None
        ) -> str:
            return await self.application_tools.update_application_status(
                application_id=application_id,
                status=status,
                interview_round=interview_round,
                interview_date=interview_date,
                interview_type=interview_type,
                recruiter_name=recruiter_name,
                recruiter_contact=recruiter_contact,
                notes=notes
            )

        @self.server.tool(
            name="naukri_get_applications",
            description="Get tracked applications with optional filters for status, company, date range."
        )
        @tool_wrapper
        async def naukri_get_applications(
            status: Optional[str] = None,
            company: Optional[str] = None,
            date_from: Optional[str] = None,
            date_to: Optional[str] = None,
            limit: int = 100
        ) -> str:
            return await self.application_tools.get_applications(
                status=status,
                company=company,
                date_from=date_from,
                date_to=date_to,
                limit=limit
            )

        @self.server.tool(
            name="naukri_get_application_stats",
            description="Get application statistics and pipeline summary including conversion rates."
        )
        @tool_wrapper
        async def naukri_get_application_stats(
            date_from: Optional[str] = None,
            date_to: Optional[str] = None
        ) -> str:
            return await self.application_tools.get_application_stats(date_from, date_to)

        # --- Resume Tools ---

        @self.server.tool(
            name="naukri_parse_resume",
            description="Parse resume file (PDF/DOCX) and extract structured data including skills, experience, education, achievements."
        )
        @tool_wrapper
        async def naukri_parse_resume(
            resume_path: str
        ) -> str:
            result = await self.resume_tools.parse_resume(resume_path)
            return json.dumps(result, indent=2, default=str)

        @self.server.tool(
            name="naukri_generate_tailored_resume",
            description="Generate a tailored resume for a specific job, highlighting matching skills and experience."
        )
        @tool_wrapper
        async def naukri_generate_tailored_resume(
            resume_path: str,
            job_url: str,
            job_data: Optional[Dict[str, Any]] = None,
            output_path: str = ""
        ) -> str:
            return await self.resume_tools.generate_tailored_resume(
                resume_path=resume_path,
                job_url=job_url,
                job_data=job_data,
                output_path=output_path
            )

        @self.server.tool(
            name="naukri_generate_cover_letter",
            description="Generate a customized cover letter for a job application with selectable tone."
        )
        @tool_wrapper
        async def naukri_generate_cover_letter(
            resume_path: str,
            job_url: str,
            job_data: Optional[Dict[str, Any]] = None,
            output_path: str = "",
            tone: str = "professional"
        ) -> str:
            return await self.resume_tools.generate_cover_letter(
                resume_path=resume_path,
                job_url=job_url,
                job_data=job_data,
                output_path=output_path,
                tone=tone
            )

        # --- Utility Tools ---

        @self.server.tool(
            name="naukri_login",
            description="Explain that users must sign in through their own visible browser."
        )
        @tool_wrapper
        async def naukri_login() -> str:
            # Do not accept credentials through model tool arguments. Use the
            # visible browser login flow so secrets are entered directly by
            # the user and the persistent browser profile stores the session.
            return (
                "Credential-based login through MCP is disabled. Open the visible Naukri login "
                "browser and sign in yourself; do not provide your password to an AI model."
            )

        @self.server.tool(
            name="naukri_login_with_otp",
            description=(
                "Start a phone + OTP login in the visible browser. Requests the OTP, then waits "
                "(up to 2 min) for the user to type it in the browser. The OTP is never passed through the model."
            )
        )
        @tool_wrapper
        async def naukri_login_with_otp(phone: str) -> str:
            # Only the phone number goes through the tool; the user enters the OTP
            # directly in the browser (requires headless=false in the config).
            return await self.profile_tools.login_with_otp(phone, None)

        @self.server.tool(
            name="naukri_check_session",
            description="Check Naukri session status and detect expiry. Returns session validity and recommended action."
        )
        @tool_wrapper
        async def naukri_check_session() -> str:
            return await self.profile_tools.check_session_status()

        @self.server.tool(
            name="naukri_ensure_session",
            description="Check the saved Naukri session without submitting credentials."
        )
        @tool_wrapper
        async def naukri_ensure_session() -> str:
            # Session check only; never pass credentials into a model-facing tool.
            return await self.profile_tools.ensure_valid_session()

        @self.server.tool(
            name="naukri_get_profile_completeness",
            description="Get profile completeness score and missing section recommendations from Naukri."
        )
        @tool_wrapper
        async def naukri_get_profile_completeness(
            profile_url: Optional[str] = None
        ) -> str:
            return await self.profile_tools.get_profile_completeness(profile_url)

        @self.server.tool(
            name="naukri_export_data",
            description="Export tracked data (jobs, applications, profile history) to CSV or JSON."
        )
        @tool_wrapper
        async def naukri_export_data(
            format: str = "csv",
            output_dir: str = "./exports",
            data_types: Optional[List[str]] = None
        ) -> str:
            if data_types is None:
                data_types = ["applications", "jobs", "profile_history"]
            return await self.application_tools.export_data(format, output_dir, data_types)

    async def run(self) -> None:
        """Run the MCP server over stdio."""
        logger.info("Starting MCP server over stdio...")
        await self.server.run_stdio_async()

    async def shutdown(self) -> None:
        """Cleanup resources."""
        logger.info("Shutting down Naukri MCP Server...")
        if self.browser:
            await self.browser.close()
        if self.db:
            await self.db.close()
        logger.info("Shutdown complete")


async def main():
    """Main entry point."""
    # Load config from file or environment
    # NAUKRI_MCP_CONFIG, else ./naukri_mcp_config.json, else the one next to this package (python/)
    candidates = [os.environ.get("NAUKRI_MCP_CONFIG"), "naukri_mcp_config.json",
                  str(Path(__file__).resolve().parent.parent / "naukri_mcp_config.json")]
    config = {}
    for c in candidates:
        if c and Path(c).exists():
            with open(c, encoding="utf-8") as f:
                config = json.load(f)
            base = Path(c).resolve().parent
            db = config.get("database_path")
            if db and not Path(os.path.expanduser(db)).is_absolute():
                config["database_path"] = str(base / db)  # relative db path = next to the config file
            logger.info(f"Config: {c}")
            break

    server = NaukriMCPServer()
    try:
        await server.initialize(config)
        await server.run()
    finally:
        await server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())

