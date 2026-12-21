from __future__ import annotations

import ctypes
from typing import Any, Callable, NoReturn, Protocol, Sequence

import pyglet
from pyglet.libs import MissingFunctionException, missing_function


_debug_api = pyglet.options.debug_api
_debug_api_trace = pyglet.options.debug_api_trace
_debug_api_trace_args = pyglet.options.debug_api_trace_args


# ctypes.c_ssize_t has provided a signed pointer-sized type since Python 3.2.
c_ptrdiff_t = ctypes.c_ssize_t


class c_void(ctypes.Structure):
    # c_void_p is a buggy return type, converting to int, so
    # POINTER(None) == c_void_p is actually written as
    # POINTER(c_void), so it can be treated as a real pointer.
    _fields_ = [('dummy', ctypes.c_int)]


class GLException(Exception):
    pass


class GLLinkFunction(Protocol):
    def __call__(
        self,
        name: str,
        restype: Any,
        argtypes: Any,
        requires: str | None = None,
        suggestions: Sequence[str] | None = None,
    ) -> Callable[..., Any]:
        ...


def create_gl_linker(get_proc_address: Callable[[str], int | None]) -> GLLinkFunction:
    """Build a context specific linker using an OpenGL proc address.

    The resolver must handle both core and extension entry points and return
    an integer address, or ``None``/zero for an unavailable function.

    It is called only while the host context is current. No platform loader fallback
    is used, so entry points cannot accidentally come from a different GL library.
    """
    function_type = ctypes.WINFUNCTYPE if pyglet.compat_platform in ('win32', 'cygwin') else ctypes.CFUNCTYPE

    def link(name: str, restype: Any, argtypes: Any, requires: str | None = None,
             suggestions: Sequence[str] | None = None) -> Callable[..., Any]:
        address = get_proc_address(name)
        if address in (None, 0, 1, 2, 3, -1, ctypes.c_void_p(-1).value):
            return missing_function(name, requires, suggestions)
        func = function_type(restype, *argtypes)(address)
        decorate_function(func, name)
        return func

    return link


def errcheck(result: Any, func: Callable, arguments: Sequence) -> Any:
    if _debug_api_trace:
        try:
            name = func.__name__
        except AttributeError:
            name = repr(func)
        if _debug_api_trace_args:
            trace_args = ', '.join([repr(arg) for arg in arguments])
            print(f'{name}({trace_args[:255]})')
        else:
            print(name)

    from pyglet.graphics.api import core, gl
    ctx = core.current_context
    if not ctx:
        raise GLException('No GL context; create a Window first')
    error = ctx.glGetError()
    if error:
        # These are the 6 possible error codes we can get in opengl core 3.3+
        error_types = {
            gl.GL_INVALID_ENUM: "Invalid enum. An unacceptable value is specified for an enumerated argument.",
            gl.GL_INVALID_VALUE: "Invalid value. A numeric argument is out of range.",
            gl.GL_INVALID_OPERATION: "Invalid operation. The specified operation is not allowed in the current state.",
            gl.GL_INVALID_FRAMEBUFFER_OPERATION: "Invalid framebuffer operation. The framebuffer object is not "
                                                 "complete.",
            gl.GL_OUT_OF_MEMORY: "Out of memory. There is not enough memory left to execute the command.",
        }
        error_msg = error_types.get(error, "Unknown error")
        msg = f'(0x{error}): {error_msg}'
        raise GLException(msg)
    return result


def decorate_function(func: Callable, name: str) -> None:
    if _debug_api and name not in ('glGetError',) and name[:3] not in ('glX', 'agl', 'wgl'):
        func.errcheck = errcheck  # type: ignore[attr-defined]
        func.__name__ = name


link_AGL: GLLinkFunction | None = None
link_GLX: GLLinkFunction | None = None
link_WGL: GLLinkFunction | None = None
link_WGL_proxy: GLLinkFunction | None = None
link_GL: GLLinkFunction
link_GL_proxy: GLLinkFunction

if pyglet.IS_DOC_BUILD:
    def link_GL(name: str, restype: Any, argtypes: Any, requires: str | None = None,  # noqa: N802, ARG001
                suggestions: Sequence[str] | None = None) -> Callable[..., Any]:
        """Return a placeholder, as documentation builds do not load the native platform bindings."""
        return missing_function(name, requires, suggestions)

    link_GL_proxy = link_GL  # noqa: N816
elif pyglet.compat_platform in ('win32', 'cygwin'):
    from pyglet.libs.win32.lib_wgl import link_GL, link_GL_proxy, link_WGL
elif pyglet.compat_platform in ('darwin', 'ios'):
    from pyglet.libs.darwin.lib_agl import link_GL, link_GL_proxy, link_AGL
elif pyglet.compat_platform.startswith('linux'):
    from pyglet.libs.linux.glx.lib_glx import link_GL, link_GL_proxy, link_GLX  # noqa: F401
else:
    raise Exception("Platform not available.")


__all__ = [
    'GLException',
    'MissingFunctionException',
    'decorate_function',
    'link_AGL',
    'link_GL',
    'link_GLX',
    'link_WGL',
    'link_WGL_proxy',
    'missing_function',
]
