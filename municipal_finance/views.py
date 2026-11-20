from django.http import Http404
from django.shortcuts import render
from django.core.files.storage import default_storage
from constance import config

from .cubes import get_manager
from .utils import jsonify, serialize, check_page_size
from .models.data_summaries import Summary
from municipal_finance import settings

from django.views.decorators.clickjacking import xframe_options_exempt

import json
from collections import OrderedDict


DUMP_FORMATS = ["csv", "xlsx"]
FORMATS = DUMP_FORMATS + ["json"]


def get_cube(name):
    """ Load the named cube from the current registered ``CubeManager``. """
    if not get_manager().has_cube(name):
        raise Http404('No such cube: %s' % name)
    return get_manager().get_cube(name)


def get_format(request):
    format = request.GET.get('format', 'json')
    if format in FORMATS:
        return format
    raise Http404()


def get_cube_with_last_updated(connection, manager, name):
    model = manager.get_cube(name).model.to_dict()
    updates_table = model.get("updates_table")
    if updates_table:
        try:
            result = connection.execute(
                f"SELECT datetime FROM {updates_table} WHERE inserted IS NOT NULL ORDER BY datetime DESC LIMIT 1 "
            ).first()
        except:
            result = connection.execute(
                f"SELECT datetime FROM {updates_table} ORDER BY datetime DESC LIMIT 1 "
            ).first()
        if result is not None:
            model["last_updated"] = result[0].strftime("%Y-%m-%dT%H:%M")
    return model


@xframe_options_exempt
def index(request):
    manager = get_manager()
    cube_names = manager.list_cubes()
    with manager.get_engine().connect() as connection:
        # Collect details for all cubes
        cubes = list(
            map(
                lambda name: (
                    name,
                    get_cube_with_last_updated(connection, manager, name),
                ),
                cube_names,
            )
        )

    summaries = Summary.objects.all()
    summary_dict = {}
    for summary in summaries:
        content = json.loads(summary.content)
        summary_dict[summary.type] = content

    cube_map = {
        "Aged Creditor Analysis" : {"cube_info":[{"slug":"aged_creditor", "version":"V1"}, {"slug":"aged_creditor_v2", "version":"V2"}]},
        "Aged Debtor Analysis" : {"cube_info":[{"slug":"aged_debtor", "version":"V1"}, {"slug":"aged_debtor_v2", "version":"V2"}]},
        "Audit Opinions" : {"cube_info":[{"slug":"audit_opinions", "no_data":"True"}]},
        "Financial Position" : {"cube_info":[{"slug":"bsheet", "version":"V1"}, {"slug":"financial_position_v2", "version":"V2"}], "formerly":"Balance Sheet"},
        "Capital Aquisition" : {"cube_info":[{"slug":"capital", "version":"V1"}, {"slug":"capital_v2", "version":"V2"}]},
        "Cash Flow" : {"cube_info":[{"slug":"cflow", "version":"V1"}, {"slug":"cflow_v2", "version":"V2"}]},
        "Grants" : {"cube_info":[{"slug":"conditional_grants", "version":"V1"}, {"slug":"grants_v2", "version":"V2"}], "formerly":"Conditional Grants"},
        "Demarcation Changes" : {"cube_info":[{"slug":"demarcation_changes", "no_data":"True"}]},
        "Income and Expenditure" : {"cube_info":[{"slug":"incexp", "version":"V1"}, {"slug":"incexp_v2", "version":"V2"}]},
        "Repairs and Maintenance" : {"cube_info":[{"slug":"repmaint", "version":"V1"}, {"slug":"repmaint_v2", "version":"V2"}]},
        "Unauthorised, Irregular, Fruitless and Wasteful Expenditure" : {"cube_info":[{"slug":"uifwexp"}]},
    }

    return render(request, 'index.html', {
        'cubes': cubes,
        'cube_count': len(cube_names),
        'summary': summary_dict,
        'cube_map' : cube_map,
    })


@xframe_options_exempt
def docs(request):
    manager = get_manager()
    cubes = []
    for cube_name in manager.list_cubes():
        cube = manager.get_cube(cube_name)
        (model,) = (cube.model.to_dict(),)
        if "item" in model["dimensions"].keys():
            if (
                "position_in_return_form"
                in model["dimensions"]["item"]["attributes"].keys()
            ):
                items = cube.members("item", order="item.position_in_return_form:asc")[
                    "data"
                ]
            else:
                items = cube.members("item")["data"]
        else:
            items = None
        cubes.append(
            {
                "model": model,
                "name": cube_name,
                "items": items,
            }
        )

    bulk_downloads = get_bulk_downloads()
    sorted_keys = sorted(bulk_downloads.keys())
    ordered_bulk_downloads = OrderedDict(
        (key, bulk_downloads[key]) for key in sorted_keys
    )

    return render(
        request,
        "docs.html",
        {
            "cubes": cubes,
            "bulk_downloads": ordered_bulk_downloads,
            "storage_url": bulk_download_base_url(),
        },
    )


def bulk_download_base_url():
    """Public URL of the bulk download folder, without a trailing slash."""
    if settings.AWS_S3_CUSTOM_DOMAIN:
        base = f"https://{settings.AWS_S3_CUSTOM_DOMAIN}"
    else:
        # Path-style URL, e.g. the local minio container
        base = f"{settings.AWS_S3_ENDPOINT_URL}/{settings.AWS_STORAGE_BUCKET_NAME}"
    path = "/".join(part for part in ["media", settings.BULK_DOWNLOAD_DIR] if part)
    return f"{base}/{path}"


@xframe_options_exempt
def embed(request, cube_name):
    return render(request, 'embed.html')


@xframe_options_exempt
def status(request):
    """ General system status report :) """
    from babbage import __version__, __doc__
    return jsonify({
        'status': 'ok',
        'api': 'babbage',
        'message': __doc__,
        'version': __version__
    })


@xframe_options_exempt
def api_root(request):
    """
    List available endpoints.
    """
    endpoints = [
        request.build_absolute_uri('/api/cubes'),
    ]
    return jsonify({
        'endpoints': endpoints,
        'documentation': 'https://municipaldata.treasury.gov.za/docs',
    })


@xframe_options_exempt
def cubes(request):
    """ Get a listing of all publicly available cubes. """
    manager = get_manager()
    cubes = []
    for name in manager.list_cubes():
        cube = manager.get_cube(name)
        cubes.append({
            'name': name,
            'label': cube.model.spec['label'],
            'description': cube.model.spec['description'],
            'uri': request.build_absolute_uri() + '/' + name,
        })
    return jsonify({
        'status': 'ok',
        'data': cubes
    })


@xframe_options_exempt
def cube_root(request, cube_name):
    """
    List available endpoints.
    """
    uri = request.build_absolute_uri()
    endpoints = [
        uri + '/model',
        uri + '/members',
        uri + '/facts',
        uri + '/aggregate',
    ]
    return jsonify({
        'endpoints': endpoints,
        'documentation': 'https://municipaldata.treasury.gov.za/docs',
    })


@xframe_options_exempt
def model(request, cube_name):
    """ Get the model for the specified cube. """
    manager = get_manager()
    with manager.get_engine().connect() as connection:
        model = get_cube_with_last_updated(connection, manager, cube_name)
    return jsonify({
        'status': 'ok',
        'name': cube_name,
        'model': model
    })


@xframe_options_exempt
def aggregate(request, cube_name):
    """ Perform an aggregation request. """
    cube = get_cube(cube_name)
    format = get_format(request)
    page_size = check_page_size(request.GET.get('pagesize'))
    page_max = page_size if format in DUMP_FORMATS else 20000
    result = cube.aggregate(aggregates=request.GET.get('aggregates'),
                            drilldowns=request.GET.get('drilldown'),
                            cuts=request.GET.get('cut'),
                            order=request.GET.get('order'),
                            page=request.GET.get('page'),
                            page_size=page_size,
                            page_max=page_max)
    if format == 'json':
        result['status'] = 'ok'
        return jsonify(result)
    elif format in DUMP_FORMATS:
        fields = result['attributes'] + result['aggregates']
        return serialize(format, cube_name + '_aggregate', fields, result['cells'])


@xframe_options_exempt
def facts(request, cube_name):
    """ List the fact table entries in the current cube. This is the full
    materialized dataset. """
    cube = get_cube(cube_name)
    format = get_format(request)
    page_size = check_page_size(request.GET.get('pagesize'))
    page_max = page_size if format in DUMP_FORMATS else 10000
    result = cube.facts(fields=request.GET.get('fields'),
                        cuts=request.GET.get('cut'),
                        order=request.GET.get('order'),
                        page=request.GET.get('page'),
                        page_size=page_size,
                        page_max=page_max)
    if format == 'json':
        result['status'] = 'ok'
        return jsonify(result)
    elif format in DUMP_FORMATS:
        return serialize(format, cube_name + '_facts', result['fields'], result['data'])


@xframe_options_exempt
def members_root(request, cube_name):
    cube = get_manager().get_cube(cube_name)
    (model,) = cube.model.to_dict(),
    members = model['dimensions'].keys()
    uri = request.build_absolute_uri()
    endpoints = [uri + '/' + member for member in members]
    return jsonify({
        'endpoints': endpoints,
        'documentation': 'https://municipaldata.treasury.gov.za/docs',
    })


@xframe_options_exempt
def members(request, cube_name, member_ref):
    """ List the members of a specific dimension or the distinct values of a
    given attribute. """
    cube = get_cube(cube_name)
    format = get_format(request)
    page_size = check_page_size(request.GET.get('pagesize'))
    result = cube.members(member_ref,
                          cuts=request.GET.get('cut'),
                          order=request.GET.get('order'),
                          page=request.GET.get('page'),
                          page_size=page_size)
    if format == 'json':
        result['status'] = 'ok'
        return jsonify(result)
    elif format in DUMP_FORMATS:
        return serialize(format, cube_name + '_members', result['fields'], result['data'])


@xframe_options_exempt
def table(request, cube_name):
    manager = get_manager()
    if cube_name in ['municipalities', 'officials']:
        raise Http404('No such cube: %s' % cube_name)
    cubes = {}
    select_year = config.LAST_AUDIT_YEAR
    for name in manager.list_cubes():
        if name not in ['municipalities', 'officials']:
            cubes[name] = {
                'model': manager.get_cube(name).model.to_dict(),
                'name': name,
            }
    cube = manager.get_cube(cube_name).model.to_dict()
    return render(request, 'table.html', {
        'cube_name': cube_name,
        'cube_model': cube,
        'cubes': cubes,
        'select_year': select_year,
    })


def get_bulk_downloads():
    from .bulk_download import excluded_cubes, metadata_index, storage_path

    aggregate_index = storage_path(metadata_index)

    if default_storage.exists(aggregate_index):
        with default_storage.open(aggregate_index, "r") as file:
            data = json.load(file)
        for cube_name in excluded_cubes:
            data.pop(cube_name, None)
        return data
    else:
        return {}
